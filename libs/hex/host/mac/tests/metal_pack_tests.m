// In-process HTTPS fixture. No model files, live network, permissions, devices or default stores.
#import "metal_pack.h"
#import <Foundation/Foundation.h>
#include <assert.h>
#include <fcntl.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>
#include <sys/file.h>
#include <unistd.h>

void hex_mac_wake_ui(void) {}

static atomic_uint requests, ranges;
static NSString *const abc = @"ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";
static NSString *manifest;

@interface HexPackFixture : NSURLProtocol
@end

@implementation HexPackFixture
+ (BOOL)canInitWithRequest:(NSURLRequest *)request {
    (void)request;
    return YES;
}
+ (NSURLRequest *)canonicalRequestForRequest:(NSURLRequest *)request { return request; }
- (void)stopLoading {}
- (void)startLoading {
    atomic_fetch_add(&requests, 1);
    NSURL *url = self.request.URL;
    assert([url.host isEqualToString:@"fixture.invalid"]);
    bool weight = [url.lastPathComponent isEqualToString:@"weights.bin"];
    NSString *range = [self.request valueForHTTPHeaderField:@"Range"];
    uint64_t words[5] = {0};
    assert(!hex_mac_pack_poll(words, 5, NULL, 0));
    assert(words[0] == 2 && words[3] == (weight ? (range ? 4u : 3u) : 0u) && words[4] == 6);
    NSString *text = @"abc";
    NSInteger status = 200;
    NSMutableDictionary *headers = [NSMutableDictionary dictionary];
    if (range) {
        assert(weight && [range isEqualToString:@"bytes=1-"]);
        atomic_fetch_add(&ranges, 1);
        if (![url.path hasPrefix:@"/ignore/"]) {
            status = 206;
            text = @"bc";
            headers[@"Content-Range"] = [url.path hasPrefix:@"/wrong/"] ? @"bytes 0-1/3" : @"bytes 1-2/3";
        }
    }
    if (weight && [url.path hasPrefix:@"/corrupt/"]) text = @"bad";
    if (weight && [url.path hasPrefix:@"/short/"]) text = @"a";
    NSData *body = [text dataUsingEncoding:NSUTF8StringEncoding];
    headers[@"Content-Length"] = @(body.length).stringValue;
    NSHTTPURLResponse *response = [[NSHTTPURLResponse alloc] initWithURL:url statusCode:status
                                                           HTTPVersion:@"HTTP/1.1" headerFields:headers];
    [self.client URLProtocol:self didReceiveResponse:response cacheStoragePolicy:NSURLCacheStorageNotAllowed];
    [self.client URLProtocol:self didLoadData:body];
    [self.client URLProtocolDidFinishLoading:self];
}
@end

#define UTF8(s) (const uint8_t *)(s).UTF8String, [(s) lengthOfBytesUsingEncoding:NSUTF8StringEncoding]

static bool start(uint64_t idNumber, NSString *dest, NSString *url) {
    return hex_mac_pack_start(idNumber, 23, UTF8(dest), UTF8(url), UTF8(manifest), 6, NULL, 0) != 0;
}

static void awaitJob(uint64_t idNumber, uint64_t terminal, const char *reason) {
    for (int i = 0; i < 1000; ++i) {
        uint64_t words[5] = {0};
        uint8_t msg[256] = {0};
        uint64_t n = hex_mac_pack_poll(words, 5, msg, sizeof(msg) - 1);
        assert(words[1] == idNumber && words[2] == 23 && words[3] <= words[4] && words[4] == 6);
        if (words[0] >= 5) {
            assert(words[0] == terminal);
            if (terminal == 5) assert(words[3] == 6);
            if (reason) assert(n && strstr((const char *)msg, reason));
            else assert(!n);
            return;
        }
        usleep(10000);
    }
    assert(!"Metal pack job timed out");
}

static void put(NSString *path, NSString *text) {
    assert([text writeToFile:path atomically:YES encoding:NSUTF8StringEncoding error:NULL]);
}

static void exercise(NSString *home) {
    NSFileManager *fm = NSFileManager.defaultManager;
    NSString *models = [home stringByAppendingPathComponent:@"models"];
    NSString *dest = [models stringByAppendingPathComponent:@"test-pack"];
    NSString *stage = [models stringByAppendingPathComponent:@".blood-test-pack.partial"];
    NSString *weights = [stage stringByAppendingPathComponent:@"weights.bin"];
    NSString *target = [dest stringByAppendingPathComponent:@"weights.bin"];
    NSString *base = @"https://fixture.invalid/revision";
    NSDictionary *private = @{ NSFilePosixPermissions: @0700 };
    manifest = [NSString stringWithFormat:@"index.json\t3\t%@\t\nweights.bin\t3\t%@\t", abc, abc];
    assert(!start(1, dest, @"http://fixture.invalid/revision"));
    assert(!start(1, dest, @"https://name@fixture.invalid/revision"));
    assert([fm createDirectoryAtPath:stage withIntermediateDirectories:YES attributes:private error:NULL]);

    // Cancel a blocked job. A second start must never take its slot before completion.
    NSString *lock = [models stringByAppendingPathComponent:@".metal-download.lock"];
    int fd = open(lock.fileSystemRepresentation, O_RDWR | O_CREAT, 0600);
    assert(fd >= 0 && !flock(fd, LOCK_EX));
    assert(start(1, dest, base));
    assert(!start(2, dest, base));
    hex_mac_pack_cancel();
    awaitJob(1, 6, NULL);
    close(fd);
    assert(atomic_load(&requests) == 0);

    // A short response is recoverable. Retry reuses the verified index and resumes weights.
    assert(start(2, dest, @"https://fixture.invalid/short"));
    awaitJob(2, 7, "size");
    assert(![fm fileExistsAtPath:dest] && atomic_load(&requests) == 2);
    put(weights, @"a");
    assert(start(3, dest, base));
    awaitJob(3, 5, NULL);
    assert(atomic_load(&requests) == 3 && atomic_load(&ranges) == 1);
    assert(hex_mac_pack_verify(UTF8(dest), UTF8(manifest)));
    NSString *zero = [@"" stringByPaddingToLength:64 withString:@"0" startingAtIndex:0];
    NSString *local = [NSString stringWithFormat:@"index.json\t3\t%@\t%@\nweights.bin\t3\t%@\t", zero, abc, abc];
    assert(hex_mac_pack_verify(UTF8(dest), UTF8(local)));
    NSString *unsafe = [NSString stringWithFormat:@"../index.json\t3\t%@\t", abc];
    assert(!hex_mac_pack_verify(UTF8(dest), UTF8(unsafe)));
    assert(![fm fileExistsAtPath:stage]);
    assert(start(4, dest, base));
    awaitJob(4, 5, NULL);
    assert(atomic_load(&requests) == 3);

    // A changed file with the same size invalidates the cache. Failed repair leaves it intact.
    put(target, @"xyz");
    assert(!hex_mac_pack_verify(UTF8(dest), UTF8(manifest)));
    assert(start(5, dest, @"https://fixture.invalid/corrupt"));
    awaitJob(5, 7, "Checksum");
    assert([[NSString stringWithContentsOfFile:target encoding:NSUTF8StringEncoding error:NULL] isEqualToString:@"xyz"]);
    put(weights, @"a");
    assert(start(6, dest, @"https://fixture.invalid/wrong"));
    awaitJob(6, 5, NULL);
    assert(atomic_load(&ranges) == 2 && atomic_load(&requests) == 7);
    assert(hex_mac_pack_verify(UTF8(dest), UTF8(manifest)));

    // Ignored ranges restart in-place. An optional unpinned alignment file fails closed.
    put(target, @"xyz");
    assert([fm createDirectoryAtPath:stage withIntermediateDirectories:YES attributes:private error:NULL]);
    put(weights, @"a");
    assert(start(7, dest, @"https://fixture.invalid/ignore"));
    awaitJob(7, 5, NULL);
    assert(atomic_load(&ranges) == 3 && hex_mac_pack_verify(UTF8(dest), UTF8(manifest)));
    put([dest stringByAppendingPathComponent:@"alignment.json"], @"abc");
    assert(!hex_mac_pack_verify(UTF8(dest), UTF8(manifest)));

    // Neither hard links nor symlinks in partial state may write through to a foreign pack.
    NSString *foreign = [home stringByAppendingPathComponent:@"foreign"];
    put(foreign, @"untouched");
    assert([fm createDirectoryAtPath:stage withIntermediateDirectories:YES attributes:private error:NULL]);
    assert(!link(foreign.fileSystemRepresentation, weights.fileSystemRepresentation));
    assert(start(8, dest, base));
    awaitJob(8, 7, "Unsafe");
    assert(!unlink(weights.fileSystemRepresentation));
    assert(!symlink(foreign.fileSystemRepresentation, weights.fileSystemRepresentation));
    assert(start(9, dest, base));
    awaitJob(9, 7, "staging");
    assert([[NSString stringWithContentsOfFile:foreign encoding:NSUTF8StringEncoding error:NULL] isEqualToString:@"untouched"]);

    NSString *rust = [home stringByAppendingPathComponent:@"hex-test"];
    assert([fm createDirectoryAtPath:rust withIntermediateDirectories:YES attributes:private error:NULL]);
    assert(start(10, [rust stringByAppendingPathComponent:@"models/test-pack"], base));
    awaitJob(10, 7, "folder");
    assert(![fm fileExistsAtPath:[rust stringByAppendingPathComponent:@"models"]]);
}

int main(void) {
    @autoreleasepool {
        NSString *home = [NSTemporaryDirectory() stringByAppendingPathComponent:NSUUID.UUID.UUIDString];
        NSFileManager *fm = NSFileManager.defaultManager;
        assert([fm createDirectoryAtPath:home withIntermediateDirectories:NO attributes:nil error:NULL]);
        exercise(home);
        assert([fm removeItemAtPath:home error:NULL]);
        puts("Passed Metal pack transfer, integrity and isolation checks");
    }
    return 0;
}
