#import "hex_host.h"
#import <AppKit/AppKit.h>
#include <assert.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

uint64_t hx_tap_list_has_key_events(const CGEventTapInformation *taps, uint32_t count, pid_t self_pid);

static uint64_t is_rep(const char *s) {
    return hex_mac_bundle_replaceable((const uint8_t *)s, strlen(s));
}

extern NSPanel *hex_make_release_notes_panel(NSString *version, NSString *body);

static void test_notes_offscreen(void) {
    [NSApplication sharedApplication];
    setenv("BLOOD_HEX_NO_DIALOG", "1", 1);
    assert(!hex_mac_show_release_notes((const uint8_t *)"1", 1, (const uint8_t *)"Test", 4));
    assert(!hex_make_release_notes_panel(@"1", @""));
    assert(!hex_make_release_notes_panel(@"1", @"First\n\nLast"));
    assert(!hex_make_release_notes_panel(@"1", @"1\n2\n3\n4\n5"));
    NSString *text = [@"Example change with wrapped text. " stringByPaddingToLength:140
            withString:@"More detail. " startingAtIndex:0];
    for (NSUInteger count = 1; count <= 4; ++count) {
        NSString *body = [[[NSArray arrayWithObjects:text, text, text, text, nil]
            subarrayWithRange:NSMakeRange(0, count)] componentsJoinedByString:@"\n"];
        NSPanel *panel = hex_make_release_notes_panel(@"4.0.0-beta.18.3", body);
        assert(panel && !panel.visible && !panel.hidesOnDeactivate && panel.becomesKeyOnlyIfNeeded);
        assert(panel.styleMask & NSWindowStyleMaskNonactivatingPanel);
        assert(panel.styleMask & NSWindowStyleMaskClosable);
        NSView *content = panel.contentView;
        assert(NSHeight(content.frame) < 620);
        NSUInteger paragraphs = 0;
        CGFloat top = NSHeight(content.frame);
        NSButton *done = nil;
        for (NSView *view in content.subviews) {
            assert(NSContainsRect(content.bounds, view.frame));
            if ([view isKindOfClass:NSButton.class]) done = (NSButton *)view;
            if (![view isKindOfClass:NSTextField.class]) continue;
            NSTextField *label = (NSTextField *)view;
            assert(NSMaxY(label.frame) <= top);
            top = NSMinY(label.frame);
            if ([label.stringValue isEqualToString:text]) {
                assert(NSHeight(label.frame) > 32);
                ++paragraphs;
            }
        }
        assert(paragraphs == count && done && done.target == panel);
        assert(done.action == @selector(performClose:) && NSMaxY(done.frame) < top);
        [panel close];
    }
}

int main(void) {
    @autoreleasepool {
        test_notes_offscreen();
        char tmpl[] = "/tmp/hex-upd-test-XXXXXX";
        assert(mkdtemp(tmpl) != NULL);
        char app[1024];
        snprintf(app, sizeof(app), "%s/Hex.app", tmpl);
        assert(mkdir(app, 0755) == 0);
        assert(is_rep(app) == 1u);

        char missing[1024];
        snprintf(missing, sizeof(missing), "%s/Missing.app", tmpl);
        assert(is_rep(missing) == 0u);

        char regfile[1024];
        snprintf(regfile, sizeof(regfile), "%s/File.app", tmpl);
        FILE *f = fopen(regfile, "wb");
        assert(f != NULL);
        fclose(f);
        assert(is_rep(regfile) == 0u);

        char sym[1024];
        snprintf(sym, sizeof(sym), "%s/Link.app", tmpl);
        assert(symlink(app, sym) == 0);
        assert(is_rep(sym) == 0u);

        assert(is_rep("Hex.app") == 0u);
        assert(is_rep("/tmp/not-an-app") == 0u);
        assert(is_rep("/.app") == 0u);
        assert(is_rep("/System/Applications/Safari.app") == 0u);

        // Relaunch helper strictly rejects invalid paths without spawning anything.
        assert(hex_mac_relaunch_bundle(NULL, 0) == 0u);
        assert(hex_mac_relaunch_bundle((const uint8_t *)"", 0) == 0u);
        assert(hex_mac_relaunch_bundle((const uint8_t *)"Hex.app", 7) == 0u);
        assert(hex_mac_relaunch_bundle((const uint8_t *)"/tmp/not-an-app", 15) == 0u);
        assert(hex_mac_relaunch_bundle((const uint8_t *)"/tmp/a\0b.app", 12) == 0u);

        // Redirect stderr only when STDERR_FILENO is /dev/null (never hijack a pipe/file).
        char logp[1024], logbak[1024], logsym[1024], custom[1024];
        snprintf(logp, sizeof(logp), "%s/stderr.log", tmpl);
        snprintf(logbak, sizeof(logbak), "%s/stderr.log.1", tmpl);
        snprintf(logsym, sizeof(logsym), "%s/sym.log", tmpl);
        snprintf(custom, sizeof(custom), "%s/custom.log", tmpl);
        int saved_err = dup(STDERR_FILENO);
        assert(saved_err >= 0);

        int cfd = open(custom, O_WRONLY | O_CREAT | O_TRUNC, 0600);
        assert(cfd >= 0);
        assert(dup2(cfd, STDERR_FILENO) >= 0);
        close(cfd);
        assert(hex_mac_redirect_stderr_if_null((const uint8_t *)logp, strlen(logp)) == 0u);
        assert(access(logp, F_OK) != 0);

        // Symlink target is refused cleanly without redirecting.
        assert(symlink(custom, logsym) == 0);
        int nfd = open("/dev/null", O_WRONLY);
        assert(nfd >= 0);
        assert(dup2(nfd, STDERR_FILENO) >= 0);
        close(nfd);
        assert(hex_mac_redirect_stderr_if_null((const uint8_t *)logsym, strlen(logsym)) == 0u);

        // /dev/null redirects to 0600 log file and returns current pid.
        assert(hex_mac_redirect_stderr_if_null((const uint8_t *)logp, strlen(logp)) == (uint64_t)getpid());
        fprintf(stderr, "hello-trap\n");
        struct stat lst;
        assert(lstat(logp, &lst) == 0 && S_ISREG(lst.st_mode) && (lst.st_mode & 0777) == 0600);
        assert(lst.st_size >= 11);

        // Existing log > 2 MiB rotates to stderr.log.1 on next /dev/null redirect.
        assert(truncate(logp, (off_t)(2 * 1024 * 1024 + 16)) == 0);
        nfd = open("/dev/null", O_WRONLY);
        assert(nfd >= 0);
        assert(dup2(nfd, STDERR_FILENO) >= 0);
        close(nfd);
        assert(hex_mac_redirect_stderr_if_null((const uint8_t *)logp, strlen(logp)) == (uint64_t)getpid());
        assert(dup2(saved_err, STDERR_FILENO) >= 0);
        close(saved_err);
        struct stat bst;
        assert(lstat(logbak, &bst) == 0 && bst.st_size == (off_t)(2 * 1024 * 1024 + 16));
        assert(lstat(logp, &lst) == 0 && lst.st_size == 0);

        // Raw listen-access preflight is non-prompting and returns 0 or 1.
        uint64_t la = hex_mac_hotkey_listen_access();
        assert(la == 0u || la == 1u);

        // Effective hotkey event-mask probe (pure filter + zero-handle guard).
        assert(hex_mac_hotkey_has_key_events(0u) == 0u);
        const pid_t self_pid = 4242;
        assert(hx_tap_list_has_key_events(NULL, 0u, self_pid) == 1u);
        CGEventTapInformation t;
        memset(&t, 0, sizeof(t));
        assert(hx_tap_list_has_key_events(&t, 0u, self_pid) == 1u);

        // (a) Exact stripped mask from #4985 (flagsChanged + mouse, no keyDown/keyUp).
        t.tappingProcess = self_pid;
        t.tapPoint = kCGSessionEventTap;
        t.enabled = true;
        t.eventsOfInterest = (CGEventMask)0xe0010deuLL;
        assert(hx_tap_list_has_key_events(&t, 1u, self_pid) == 0u);

        // (b) keyDown only (missing keyUp) is still flagged as stripped.
        t.eventsOfInterest = CGEventMaskBit(kCGEventFlagsChanged) | CGEventMaskBit(kCGEventKeyDown);
        assert(hx_tap_list_has_key_events(&t, 1u, self_pid) == 0u);

        // (c) Healthy tap with keyDown | keyUp | flagsChanged.
        t.eventsOfInterest = CGEventMaskBit(kCGEventFlagsChanged)
                           | CGEventMaskBit(kCGEventKeyDown)
                           | CGEventMaskBit(kCGEventKeyUp);
        assert(hx_tap_list_has_key_events(&t, 1u, self_pid) == 1u);

        // (d) Another PID's stripped tap is ignored.
        t.tappingProcess = self_pid + 1;
        t.eventsOfInterest = (CGEventMask)0xe0010deuLL;
        assert(hx_tap_list_has_key_events(&t, 1u, self_pid) == 1u);

        // (e) Disabled tap, non-session tap, and unrelated mask are ignored.
        t.tappingProcess = self_pid;
        t.enabled = false;
        assert(hx_tap_list_has_key_events(&t, 1u, self_pid) == 1u);
        t.enabled = true;
        t.tapPoint = kCGHIDEventTap;
        assert(hx_tap_list_has_key_events(&t, 1u, self_pid) == 1u);
        t.tapPoint = kCGSessionEventTap;
        t.eventsOfInterest = CGEventMaskBit(kCGEventScrollWheel);
        assert(hx_tap_list_has_key_events(&t, 1u, self_pid) == 1u);

        // (f) One healthy matching tap alongside a stripped one counts as healthy.
        CGEventTapInformation pair[2];
        memset(pair, 0, sizeof(pair));
        pair[0] = t;
        pair[0].eventsOfInterest = (CGEventMask)0xe0010deuLL;
        pair[1] = t;
        pair[1].eventsOfInterest = (CGEventMask)0xe0010deuLL
                                 | CGEventMaskBit(kCGEventKeyDown)
                                 | CGEventMaskBit(kCGEventKeyUp);
        assert(hx_tap_list_has_key_events(pair, 2u, self_pid) == 1u);

        [[NSFileManager defaultManager] removeItemAtPath:[NSString stringWithUTF8String:tmpl] error:nil];
        printf("ok: updater bundle and offscreen release notes (ASan + UBSan)\n");
    }
    return 0;
}
