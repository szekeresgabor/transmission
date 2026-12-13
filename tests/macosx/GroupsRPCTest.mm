// SPDX-License-Identifier: MIT
#import "GroupsRPC.h"
#include <cassert>

@interface TestTransfer : NSObject
@property(nonatomic, copy) NSString* hashString;
@property(nonatomic, copy) NSString* name;
@property(nonatomic) NSInteger groupValue;
@end

@implementation TestTransfer
- (void)setGroupValue:(NSInteger)group determinationType:(TorrentDeterminationType)type
{
    assert(type == TorrentDeterminationUserSpecified);
    self.groupValue = group;
}
@end

int main()
{
    @autoreleasepool
    {
        NSString* suite = [@"org.transmission.groups.test." stringByAppendingString:NSUUID.UUID.UUIDString];
        NSUserDefaults* prefs = [[NSUserDefaults alloc] initWithSuiteName:suite];
        GroupsController* model = [[GroupsController alloc] initWithDefaults:prefs];
        auto const count = model.numberOfGroups;
        auto* const initial = model.groupsRevision;
        TestTransfer* first = [[TestTransfer alloc] init];
        first.hashString = @"abc";
        first.name = @"Beach";
        first.groupValue = -1;
        TestTransfer* second = [[TestTransfer alloc] init];
        second.hashString = @"def";
        second.groupValue = -1;
        NSArray<Torrent*>* transfers = (id) @[ first, second ];
        auto change = [&](NSDictionary* request)
        {
            NSMutableDictionary* params = [request mutableCopy];
            params[@"revision"] = model.groupsRevision;
            return MacGroups::change(model, transfers, params);
        };
        assert(
            !change(@{ @"action" : @"create", @"name" : @"Nature", @"color" : @"#00ccff", @"directory" : @"/Archive/Nature" }));
        assert(model.numberOfGroups == count + 1);
        NSNumber* index = @([model indexForRow:count]);
        assert(MacGroups::change(model, transfers, @{ @"action" : @"delete", @"revision" : initial, @"group" : index }));
        assert(change(@{@"action" : @"assign", @"hashes" : @[ @"abc", @"missing" ], @"group" : index}));
        assert(first.groupValue == -1);
        assert(!change(@{@"action" : @"assign", @"hashes" : @[ @"ABC", @"def" ], @"group" : index}));
        NSDictionary* snapshot = MacGroups::snapshot(model, transfers);
        assert([snapshot[@"assignments"] count] == 2);
        assert([snapshot[@"groups"][count][@"directory"] isEqual:@"/Archive/Nature"]);
        assert(!change(@{@"action" : @"assign", @"hashes" : @[ @"abc" ], @"group" : @(-1)}));
        assert(first.groupValue == -1 && second.groupValue == index.integerValue);
        assert(!change(@{
            @"action" : @"update",
            @"group" : index,
            @"name" : @"Travel",
            @"color" : @"#ff4400",
            @"directory" : NSNull.null
        }));
        assert(!MacGroups::validDirectory(@"/test/../other"));
        assert(!MacGroups::parseColor(@"#ffffff0"));
        NSPredicate* rule = [NSPredicate predicateWithFormat:@"name CONTAINS[c] %@", @"beach"];
        for (NSNumber* group in @[ @0, index ])
        {
            [model setAutoAssignRules:rule forIndex:group.integerValue];
            [model setUsesAutoAssignRules:YES forIndex:group.integerValue];
        }
        assert([model groupIndexForTorrent:(id)first] == 0);
        NSDictionary* schema = [model ruleSchemaForIndex:0];
        assert([schema[@"Operator"] integerValue] == 99);
        NSMutableDictionary* update = [@{
            @"action" : @"update",
            @"group" : index,
            @"name" : @"Travel",
            @"color" : @"#ff4400",
            @"directory" : NSNull.null,
            @"automatic" : @YES,
            @"rule" : @{ @"Type" : @"Unknown" }
        } mutableCopy];
        assert(change(update));
        update[@"rule"] = @{@"Type" : @"Compound", @"Compound" : @1, @"Subpredicates" : @[ schema ]};
        assert(!change(update));
        assert([[model ruleSchemaForIndex:index.integerValue] isEqual:update[@"rule"]]);
        assert(!change(@{@"action" : @"move", @"group" : index, @"position" : @0}));
        GroupsController* restored = [[GroupsController alloc] initWithDefaults:prefs];
        assert([restored groupIndexForTorrent:(id)first] == index.integerValue);
        assert([[restored nameForIndex:index.integerValue] isEqual:@"Travel"]);
        assert(![restored usesCustomDownloadLocationForIndex:index.integerValue]);
        update[@"automatic"] = @NO;
        assert(!change(update));
        assert([model groupIndexForTorrent:(id)first] == 0);
        assert(!change(@{ @"action" : @"delete", @"group" : index }));
        assert(model.numberOfGroups == count);
        [prefs removePersistentDomainForName:suite];
        puts("Native group operations, assignments, persistence and rule priority passed.");
    }
}
