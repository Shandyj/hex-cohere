// File and HTTPS operations only. Blood supplies the pinned member list, source,
// destination, slot and job ID. No external store is ever passed to the writer.
#import "metal_pack.h"
#import "hex_host.h"
#import <CommonCrypto/CommonDigest.h>
#import <Foundation/Foundation.h>
#include "cohere_metal/runtime.h"
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

enum {
    PackWaiting = 1, PackDownloading, PackVerifying, PackInstalling, PackDone, PackCancelled, PackFailed
};
static const int directoryFlags = O_RDONLY | O_CLOEXEC | O_DIRECTORY | O_NOFOLLOW;

uint64_t hex_mac_pack_supported(void) {
    static bool supported;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        @autoreleasepool {
            // Ask the same runtime that will load the pack. This does not load any weights.
            void *lib = hex_cohere_runtime();
            if (!lib) return;
            int32_t (*probe)(char **) = dlsym(lib, "hex_cohere_metal_supported");
            supported = probe && dlsym(lib, "hex_cohere_metal_load") &&
                        dlsym(lib, "hex_cohere_metal_transcribe") &&
                        dlsym(lib, "hex_cohere_metal_transcribe_cancellable") &&
                        dlsym(lib, "hex_cohere_metal_keep_warm_async") &&
                        dlsym(lib, "hex_cohere_metal_release") &&
                        dlsym(lib, "hex_cohere_metal_free_string") && probe(NULL) == 1;
        }
    });
    return supported;
}

static NSString *decode(const uint8_t *s, size_t n) {
    if (!s || !n || n > 8192 || memchr(s, 0, n)) return nil;
    return [[NSString alloc] initWithBytes:s length:n encoding:NSUTF8StringEncoding];
}

@interface HexPackFile : NSObject {
@public
    NSString *name, *sha, *alternate;
    uint64_t bytes;
}
@end
@implementation HexPackFile
@end

static bool validDigest(NSString *s) {
    const char *hex = s.UTF8String;
    return s.length == 64 && hex && strspn(hex, "0123456789abcdef") == 64;
}

static NSArray<HexPackFile *> *parseFiles(NSString *manifest, uint64_t expected) {
    NSArray<NSString *> *rows = [manifest componentsSeparatedByString:@"\n"];
    if (rows.count == 0 || rows.count > 16) return nil;
    NSMutableArray *files = [NSMutableArray array];
    NSMutableSet *seen = [NSMutableSet set];
    uint64_t total = 0;
    for (NSString *row in rows) {
        NSArray<NSString *> *cols = [row componentsSeparatedByString:@"\t"];
        if (cols.count != 4) return nil;
        HexPackFile *file = [HexPackFile new];
        file->name = cols[0];
        const char *leaf = file->name.UTF8String;
        if (!leaf || !*leaf || *leaf == '.' || strlen(leaf) > 120 ||
            strspn(leaf, "abcdefghijklmnopqrstuvwxyz0123456789._-") != strlen(leaf) ||
            [seen containsObject:file->name]) return nil;
        [seen addObject:file->name];
        file->bytes = cols[1].longLongValue;
        if (!file->bytes || file->bytes > (1ULL << 34) ||
            ![cols[1] isEqualToString:@(file->bytes).stringValue]) return nil;
        file->sha = cols[2];
        file->alternate = cols[3];
        if (!validDigest(file->sha) || (file->alternate.length && !validDigest(file->alternate))) return nil;
        total += file->bytes;
        [files addObject:file];
    }
    return expected && expected != total ? nil : files;
}

@interface HexPackJob : NSObject {
@public
    uint64_t jobID, slot, total, state, done;
    NSString *error;
    NSURLSessionDataTask *task;
    bool cancelled;
}
@end
@implementation HexPackJob
@end

// Single writer until terminal publication, including cancellation and lock release.
static HexPackJob *currentJob;

static bool stopping(HexPackJob *job) {
    if (!job) return false;
    @synchronized (HexPackJob.class) { return job->cancelled; }
}

static void update(HexPackJob *job, uint64_t state, uint64_t bytes) {
    bool wake;
    @synchronized (HexPackJob.class) {
        wake = state != job->state || bytes * 100 / job->total != job->done * 100 / job->total;
        job->state = state;
        job->done = bytes;
    }
    if (wake) hex_mac_wake_ui();
}

void hex_mac_pack_cancel(void) {
    @autoreleasepool {
        NSURLSessionDataTask *task = nil;
        @synchronized (HexPackJob.class) {
            if (!currentJob || currentJob->state >= PackInstalling) return;
            currentJob->cancelled = true;
            task = currentJob->task;
        }
        [task cancel];
    }
}

uint64_t hex_mac_pack_poll(uint64_t *words, uint64_t count, uint8_t *err, uint64_t capacity) {
    if (!words || count < 5) return 0;
    @synchronized (HexPackJob.class) {
        if (!currentJob) {
            memset(words, 0, 5 * sizeof(*words));
            return 0;
        }
        words[0] = currentJob->state;
        words[1] = currentJob->jobID;
        words[2] = currentJob->slot;
        words[3] = currentJob->done;
        words[4] = currentJob->total;
        if (!err || !capacity || !currentJob->error) return 0;
        const char *msg = currentJob->error.UTF8String;
        size_t n = strnlen(msg, capacity);
        memcpy(err, msg, n);
        return n;
    }
}

// Never trust receipts in other apps' stores. Memoize actual hashes only in process,
// invalidated by replacement or changes to contents/metadata, even with restored mtime.
static NSString *identity(const struct stat *st) {
    return [NSString stringWithFormat:@"%d:%llu:%u:%lld:%ld:%ld:%ld:%ld",
            (int)st->st_dev, (unsigned long long)st->st_ino, (unsigned)st->st_gen, (long long)st->st_size,
            (long)st->st_ctimespec.tv_sec, st->st_ctimespec.tv_nsec,
            (long)st->st_mtimespec.tv_sec, st->st_mtimespec.tv_nsec];
}

static NSString *fileDigest(int fd, uint64_t expected, HexPackJob *job) {
    struct stat before, after;
    if (fstat(fd, &before) || !S_ISREG(before.st_mode) || (uint64_t)before.st_size != expected) return nil;
    // Fixed-cap dictionary immune to NSCache memory-pressure eviction so idle
    // model reloads never synchronously re-hash a 2.16 GB weights file on key-down.
    static NSMutableDictionary<NSString *, NSString *> *cache;
    static NSMutableArray<NSString *> *order;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        cache = [NSMutableDictionary dictionaryWithCapacity:64];
        order = [NSMutableArray arrayWithCapacity:64];
    });
    NSString *key = identity(&before);
    @synchronized (cache) {
        NSString *cached = cache[key];
        if (cached) return cached;
    }

    const size_t chunk = 1024 * 1024;
    uint8_t *buf = malloc(chunk);
    if (!buf) return nil;
    CC_SHA256_CTX ctx;
    CC_SHA256_Init(&ctx);
    uint64_t offset = 0;
    while (offset < expected && !stopping(job)) {
        ssize_t n = pread(fd, buf, chunk, (off_t)offset);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) break;
        CC_SHA256_Update(&ctx, buf, (CC_LONG)n);
        offset += n;
    }
    free(buf);
    if (offset != expected || fstat(fd, &after) || ![key isEqualToString:identity(&after)]) return nil;
    unsigned char digest[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256_Final(digest, &ctx);
    char hex[65];
    for (unsigned i = 0; i < sizeof(digest); ++i) snprintf(hex + 2 * i, 3, "%02x", digest[i]);
    NSString *value = [NSString stringWithUTF8String:hex];
    @synchronized (cache) {
        if (!cache[key]) {
            if (order.count >= 64) {
                NSString *oldest = order[0];
                [order removeObjectAtIndex:0];
                [cache removeObjectForKey:oldest];
            }
            [order addObject:key];
        }
        cache[key] = value;
    }
    return value;
}

static bool matches(int fd, HexPackFile *file, HexPackJob *job) {
    NSString *actual = fileDigest(fd, file->bytes, job);
    return [actual isEqualToString:file->sha] || [actual isEqualToString:file->alternate];
}

static bool verified(int folder, NSArray<HexPackFile *> *files, HexPackJob *job) {
    if (folder < 0 || !files.count) return false;
    bool hasAlignment = false;
    for (HexPackFile *file in files) {
        if (stopping(job)) return false;
        int fd = openat(folder, file->name.UTF8String, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
        if (fd < 0) return false;
        bool ok = matches(fd, file, job);
        close(fd);
        if (!ok) return false;
        if ([file->name isEqualToString:@"alignment.json"]) hasAlignment = true;
    }
    // Do not let an optional, unpinned alignment file enter the Swift runtime.
    struct stat st;
    return hasAlignment || (fstatat(folder, "alignment.json", &st, AT_SYMLINK_NOFOLLOW) && errno == ENOENT);
}

uint64_t hex_mac_pack_verify(const uint8_t *path, uint64_t path_len, const uint8_t *manifest, uint64_t manifest_len) {
    @autoreleasepool {
        NSString *dir = decode(path, path_len);
        if (!dir) return 0;
        int folder = open(dir.fileSystemRepresentation, directoryFlags);
        if (folder < 0) return 0;
        bool ok = verified(folder, parseFiles(decode(manifest, manifest_len), 0), nil);
        close(folder);
        return ok;
    }
}

static bool allowedURL(NSURL *url) {
    if (!url.host.length || url.user || url.password) return false;
    return [url.scheme.lowercaseString isEqualToString:@"https"];
}

static void requestRange(NSMutableURLRequest *request, uint64_t offset) {
    [request setValue:@"identity" forHTTPHeaderField:@"Accept-Encoding"];
    if (offset) {
        NSString *range = [NSString stringWithFormat:@"bytes=%llu-", (unsigned long long)offset];
        [request setValue:range forHTTPHeaderField:@"Range"];
    }
}

@interface HexPackTransfer : NSObject <NSURLSessionDataDelegate> {
@public
    HexPackJob *job;
    uint64_t offset, expected, previous;
    int fd;
    bool retryFromZero, accepted;
    NSString *failure;
    dispatch_semaphore_t finished;
}
@end

@implementation HexPackTransfer
- (void)URLSession:(NSURLSession *)session task:(NSURLSessionTask *)task
willPerformHTTPRedirection:(NSHTTPURLResponse *)response newRequest:(NSURLRequest *)request
 completionHandler:(void (^)(NSURLRequest *))complete {
    (void)session;
    (void)response;
    if (!allowedURL(request.URL)) {
        failure = @"Refused unsafe model redirect";
        [task cancel];
        complete(nil);
        return;
    }
    NSMutableURLRequest *next = [request mutableCopy];
    requestRange(next, offset);
    complete(next);
}

- (void)URLSession:(NSURLSession *)session dataTask:(NSURLSessionDataTask *)task
didReceiveResponse:(NSURLResponse *)response completionHandler:(void (^)(NSURLSessionResponseDisposition))complete {
    (void)session;
    (void)task;
    NSHTTPURLResponse *http = [response isKindOfClass:NSHTTPURLResponse.class] ? (NSHTTPURLResponse *)response : nil;
    NSString *encoding = [http valueForHTTPHeaderField:@"Content-Encoding"].lowercaseString;
    if (!http || !allowedURL(http.URL) || (encoding.length && ![encoding isEqualToString:@"identity"])) {
        failure = @"Unexpected model download response";
    } else if (http.statusCode == 206 && offset) {
        NSString *range = [NSString stringWithFormat:@"bytes %llu-%llu/%llu", (unsigned long long)offset,
                           (unsigned long long)(expected - 1), (unsigned long long)expected];
        retryFromZero = ![[http valueForHTTPHeaderField:@"Content-Range"] isEqualToString:range];
    } else if (http.statusCode == 200) {
        // A mirror may ignore Range. Its complete response replaces our partial prefix.
        if (offset && ftruncate(fd, 0)) failure = @"Could not reset incomplete model";
        offset = 0;
    } else if (http.statusCode == 416 && offset) {
        retryFromZero = true;
    } else {
        failure = [NSString stringWithFormat:@"Model download failed (HTTP %ld)", (long)http.statusCode];
    }
    if (!failure && !retryFromZero && http.expectedContentLength >= 0 &&
        (uint64_t)http.expectedContentLength != expected - offset) failure = @"Unexpected model file size";
    accepted = !failure && !retryFromZero && !stopping(job);
    complete(accepted ? NSURLSessionResponseAllow : NSURLSessionResponseCancel);
}

- (void)URLSession:(NSURLSession *)session dataTask:(NSURLSessionDataTask *)task didReceiveData:(NSData *)data {
    (void)session;
    if (data.length > expected - offset) failure = @"Model download exceeded pinned size";
    if (!accepted || failure || stopping(job)) {
        [task cancel];
        return;
    }
    const uint8_t *buf = data.bytes;
    size_t written = 0;
    while (written < data.length) {
        ssize_t n = pwrite(fd, buf + written, data.length - written, (off_t)offset);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) {
            failure = errno == ENOSPC ? @"Not enough disk space for model" : @"Could not write model file";
            [task cancel];
            return;
        }
        written += (size_t)n;
        offset += (uint64_t)n;
    }
    update(job, PackDownloading, previous + offset);
}

- (void)URLSession:(NSURLSession *)session task:(NSURLSessionTask *)task didCompleteWithError:(NSError *)error {
    (void)session;
    (void)task;
    if (!failure && !retryFromZero && error && !stopping(job)) {
        failure = [NSString stringWithFormat:@"Network error (%ld). Retry to resume.", (long)error.code];
    }
    dispatch_semaphore_signal(finished);
}
@end

static NSString *fetch(HexPackJob *job, NSURL *url, NSString *agent, int fd,
                       uint64_t offset, uint64_t expected, uint64_t previous) {
    for (;;) {
        if (stopping(job)) return @"Cancelled";
        if (!allowedURL(url)) return @"Invalid model download URL";
        update(job, PackDownloading, previous + offset);
        HexPackTransfer *transfer = [HexPackTransfer new];
        transfer->job = job;
        transfer->fd = fd;
        transfer->offset = offset;
        transfer->expected = expected;
        transfer->previous = previous;
        transfer->finished = dispatch_semaphore_create(0);

        NSURLSessionConfiguration *cfg = NSURLSessionConfiguration.ephemeralSessionConfiguration;
#ifdef HEX_PACK_UNIT_TESTS
        cfg.protocolClasses = @[NSClassFromString(@"HexPackFixture")];
#endif
        cfg.requestCachePolicy = NSURLRequestReloadIgnoringLocalCacheData;
        cfg.URLCache = nil;
        cfg.HTTPCookieStorage = nil;
        cfg.URLCredentialStorage = nil;
        cfg.timeoutIntervalForRequest = 60;
        cfg.timeoutIntervalForResource = 7200;
        NSOperationQueue *queue = [NSOperationQueue new];
        queue.maxConcurrentOperationCount = 1;
        NSURLSession *session = [NSURLSession sessionWithConfiguration:cfg delegate:transfer delegateQueue:queue];
        NSMutableURLRequest *request = [NSMutableURLRequest requestWithURL:url];
        requestRange(request, offset);
        if (agent.length) [request setValue:agent forHTTPHeaderField:@"User-Agent"];
        NSURLSessionDataTask *task = [session dataTaskWithRequest:request];
        @synchronized (HexPackJob.class) {
            if (job->cancelled || !task) {
                [session invalidateAndCancel];
                return @"Could not start model download";
            }
            job->task = task;
        }
        [task resume];
        dispatch_semaphore_wait(transfer->finished, DISPATCH_TIME_FOREVER);
        @synchronized (HexPackJob.class) { job->task = nil; }
        [session finishTasksAndInvalidate];
        if (fsync(fd)) return @"Could not save model download";
        if (stopping(job)) return @"Cancelled";
        if (transfer->retryFromZero && offset) {
            if (ftruncate(fd, 0)) return @"Could not restart model download";
            offset = 0;
            continue;
        }
        if (transfer->failure) return transfer->failure;
        if (!transfer->accepted || transfer->offset != expected) return @"Incomplete download. Retry to resume.";
        return nil;
    }
}

static NSString *prepareFile(HexPackJob *job, HexPackFile *file, int fd,
                             NSURL *base, NSString *agent, uint64_t previous) {
    struct stat st;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_nlink != 1 || st.st_uid != geteuid())
        return @"Unsafe model staging file";
    uint64_t offset = (uint64_t)st.st_size;
    if (offset >= file->bytes) {
        update(job, PackVerifying, previous + file->bytes);
        if (offset == file->bytes && matches(fd, file, job)) return nil;
        if (stopping(job)) return @"Cancelled";
        if (ftruncate(fd, 0)) return @"Could not reset invalid partial model";
        offset = 0;
    }
    NSString *failure = fetch(job, [base URLByAppendingPathComponent:file->name], agent,
                              fd, offset, file->bytes, previous);
    if (failure) return failure;
    update(job, PackVerifying, previous + file->bytes);
    if (!matches(fd, file, job)) {
        if (stopping(job)) return @"Cancelled";
        // Never retry a corrupt prefix indefinitely. Keep the other verified files intact.
        if (ftruncate(fd, 0)) return @"Could not clear corrupt model download";
        return [NSString stringWithFormat:@"Checksum mismatch for %@. Please retry.", file->name];
    }
    return nil;
}

static NSString *preparePack(HexPackJob *job, int staging, NSArray<HexPackFile *> *files,
                             NSURL *base, NSString *agent) {
    uint64_t previous = 0;
    for (HexPackFile *file in files) {
        if (stopping(job)) return @"Cancelled";
        int fd = openat(staging, file->name.UTF8String, O_RDWR | O_CLOEXEC | O_NOFOLLOW | O_CREAT | O_NONBLOCK, 0600);
        if (fd < 0) return @"Could not open model staging file";
        NSString *failure = prepareFile(job, file, fd, base, agent, previous);
        close(fd);
        if (failure) return failure;
        previous += file->bytes;
    }
    if (!verified(staging, files, job) || fsync(staging)) return @"Could not verify complete model directory";
    return nil;
}

static NSString *install(HexPackJob *job, int root, NSString *name,
                         NSArray<HexPackFile *> *files, NSURL *base, NSString *agent) {
    const char *leaf = name.fileSystemRepresentation;
    int existing = openat(root, leaf, directoryFlags);
    bool replace = existing >= 0;
    if (replace) {
        update(job, PackVerifying, 0);
        bool intact = verified(existing, files, job);
        close(existing);
        if (intact) return nil;
    } else if (errno != ENOENT) {
        return @"Cannot open model directory. Check for a conflicting file or link.";
    }
    if (stopping(job)) return @"Cancelled";

    NSString *partial = [NSString stringWithFormat:@".blood-%@.partial", name];
    const char *stage = partial.fileSystemRepresentation;
    if (mkdirat(root, stage, 0700) && errno != EEXIST) return @"Could not create model staging directory";
    int staging = openat(root, stage, directoryFlags);
    if (staging < 0) return @"Could not open model staging directory";
    struct stat st, named;
    NSString *failure = nil;
    if (fstat(staging, &st) || st.st_uid != geteuid() || (st.st_mode & 0022)) {
        failure = @"Unsafe model staging directory";
    } else {
        failure = preparePack(job, staging, files, base, agent);
    }
    close(staging);
    if (failure) return failure;
    if (fstatat(root, stage, &named, AT_SYMLINK_NOFOLLOW) || named.st_dev != st.st_dev || named.st_ino != st.st_ino)
        return @"Model staging directory changed during download";

    // Cancellation and publication have a single ordering point. After this we report the
    // real result of the atomic rename, never a cancellation for an installed model.
    @synchronized (HexPackJob.class) {
        if (job->cancelled) return @"Cancelled";
        job->state = PackInstalling;
        job->done = job->total;
    }
    hex_mac_wake_ui();
    if (renameatx_np(root, stage, root, leaf, replace ? RENAME_SWAP : RENAME_EXCL))
        return @"Could not install verified model. Retry to finish.";
    if (replace) {
        // Retain the displaced, invalid directory for recovery. Never recursively delete it.
        NSString *backup = [NSString stringWithFormat:@".%@.replaced-%@", name, NSUUID.UUID.UUIDString];
        (void)renameatx_np(root, stage, root, backup.fileSystemRepresentation, RENAME_EXCL);
    }
    (void)fsync(root);
    return nil;
}

static int openModelRoot(NSString *dest) {
    NSString *models = dest.stringByDeletingLastPathComponent;
    if (![models.lastPathComponent isEqualToString:@"models"]) return -1;
    NSString *profile = models.stringByDeletingLastPathComponent;
    int home = open(profile.fileSystemRepresentation, directoryFlags);
    if (home < 0) return -1;
    // Guard aliases, redirects and accidental profile overrides pointing at a Rust store.
    char path[PATH_MAX];
    int root = -1;
    if (fcntl(home, F_GETPATH, path) == 0) {
        NSString *leaf = [NSString stringWithUTF8String:path].lastPathComponent.lowercaseString;
        if (leaf.length && ![leaf isEqualToString:@"hex"] && ![leaf isEqualToString:@"hex-test"] &&
            (mkdirat(home, "models", 0700) == 0 || errno == EEXIST)) {
            root = openat(home, "models", directoryFlags);
        }
    }
    close(home);
    return root;
}

static NSString *runJob(HexPackJob *job, NSString *dest, NSArray<HexPackFile *> *files,
                        NSURL *base, NSString *agent) {
    int root = openModelRoot(dest);
    if (root < 0) return @"Cannot open the app's models folder";
    int lock = openat(root, ".metal-download.lock", O_CREAT | O_RDWR | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK, 0600);
    NSString *failure = nil;
    struct stat st;
    if (lock < 0 || fstat(lock, &st) || !S_ISREG(st.st_mode) || st.st_nlink != 1) {
        failure = @"Could not open model download lock";
    } else {
        while (!stopping(job)) {
            if (!flock(lock, LOCK_EX | LOCK_NB)) {
                failure = install(job, root, dest.lastPathComponent, files, base, agent);
                break;
            }
            if (errno != EWOULDBLOCK && errno != EINTR) {
                failure = @"Could not lock models folder";
                break;
            }
            usleep(100000);
        }
    }
    if (lock >= 0) close(lock);
    close(root);
    return failure;
}

uint64_t hex_mac_pack_start(uint64_t job, uint64_t slot,
                            const uint8_t *dest, uint64_t dest_len, const uint8_t *base, uint64_t base_len,
                            const uint8_t *manifest, uint64_t manifest_len, uint64_t total,
                            const uint8_t *agent, uint64_t agent_len) {
    @autoreleasepool {
#ifndef HEX_PACK_UNIT_TESTS
        if (!hex_mac_pack_supported()) return 0;
#endif
        NSString *directory = decode(dest, dest_len);
        NSString *source = decode(base, base_len);
        NSString *ua = decode(agent, agent_len);
        NSURL *url = source ? [NSURL URLWithString:source] : nil;
        NSArray *files = parseFiles(decode(manifest, manifest_len), total);
        NSString *leaf = directory.lastPathComponent;
        if (!job || !total || !files || !directory.isAbsolutePath || !leaf.length ||
            [leaf hasPrefix:@"."] || !allowedURL(url) || url.query || url.fragment ||
            (agent_len && (!ua || [ua rangeOfCharacterFromSet:NSCharacterSet.controlCharacterSet].location != NSNotFound)))
            return 0;
        HexPackJob *next = [HexPackJob new];
        next->jobID = job;
        next->slot = slot;
        next->total = total;
        next->state = PackWaiting;
        @synchronized (HexPackJob.class) {
            if (currentJob && currentJob->state < PackDone) return 0;
            currentJob = next;
        }
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
            @autoreleasepool {
                NSString *failure = runJob(next, directory, files, url, ua);
                @synchronized (HexPackJob.class) {
                    next->state = next->cancelled ? PackCancelled : failure ? PackFailed : PackDone;
                    if (next->state == PackFailed) next->error = failure;
                    if (next->state == PackDone) next->done = total;
                }
                hex_mac_wake_ui();
            }
        });
        return 1;
    }
}
