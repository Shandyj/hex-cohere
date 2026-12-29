#import "hex_host.h"
#import <AppKit/AppKit.h>
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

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

        [[NSFileManager defaultManager] removeItemAtPath:[NSString stringWithUTF8String:tmpl] error:nil];
        printf("ok: updater bundle and offscreen release notes (ASan + UBSan)\n");
    }
    return 0;
}
