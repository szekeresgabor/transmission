// SPDX-License-Identifier: MIT
// Shared by the native controller and the isolated AppKit tests.
#pragma once

#import "GroupsController.h"
#import "Torrent.h"

namespace MacGroups
{
inline bool integer(id value)
{
    return [value isKindOfClass:NSNumber.class] && CFGetTypeID((__bridge CFTypeRef)value) != CFBooleanGetTypeID() &&
        !CFNumberIsFloatType((__bridge CFNumberRef)value) && [value longLongValue] >= -1 && [value longLongValue] <= INT_MAX;
}

inline bool validDirectory(id path)
{
    return [path isKindOfClass:NSString.class] && [path hasPrefix:@"/"] && [path length] <= 4096 &&
        ![[path pathComponents] containsObject:@".."] &&
        [path rangeOfCharacterFromSet:NSCharacterSet.controlCharacterSet].location == NSNotFound;
}

inline NSColor* parseColor(id text)
{
    if (![text isKindOfClass:NSString.class] || [text length] != 7 || ![text hasPrefix:@"#"])
    {
        return nil;
    }
    auto const digits = [NSCharacterSet characterSetWithCharactersInString:@"0123456789abcdefABCDEF"];
    if ([[text substringFromIndex:1] rangeOfCharacterFromSet:digits.invertedSet].location != NSNotFound)
    {
        return nil;
    }
    unsigned int rgb = 0;
    [[NSScanner scannerWithString:[text substringFromIndex:1]] scanHexInt:&rgb];
    return [NSColor colorWithSRGBRed:(rgb >> 16) / 255.0 green:((rgb >> 8) & 255) / 255.0 blue:(rgb & 255) / 255.0 alpha:1];
}

inline NSString* hexColor(NSColor* color)
{
    NSColor* rgb = [color colorUsingColorSpace:NSColorSpace.sRGBColorSpace] ?: NSColor.grayColor;
    return [NSString
        stringWithFormat:@"#%02lx%02lx%02lx", lround(rgb.redComponent * 255), lround(rgb.greenComponent * 255), lround(rgb.blueComponent * 255)];
}

inline NSDictionary* snapshot(GroupsController* model, NSArray<Torrent*>* torrents)
{
    NSMutableArray* groups = [NSMutableArray array];
    for (NSInteger row = 0; row < model.numberOfGroups; ++row)
    {
        NSInteger const index = [model indexForRow:row];
        id const directory = [model usesCustomDownloadLocationForIndex:index] ? [model customDownloadLocationForIndex:index] : nil;
        [groups addObject:@{
            @"id" : @(index),
            @"name" : [model nameForIndex:index] ?: @"",
            @"color" : hexColor([model colorForIndex:index]),
            @"directory" : directory ?: NSNull.null,
            @"rule" : [model ruleSchemaForIndex:index] ?: (id)NSNull.null,
            @"automatic" : @([model usesAutoAssignRulesForIndex:index])
        }];
    }
    NSMutableArray* assignments = [NSMutableArray array];
    for (Torrent* torrent in torrents)
    {
        if (torrent.groupValue >= 0)
        {
            [assignments addObject:@{@"hash" : torrent.hashString, @"group" : @(torrent.groupValue)}];
        }
    }
    return @{ @"groups" : groups, @"revision" : model.groupsRevision, @"assignments" : assignments };
}

inline NSString* validateGroup(GroupsController* model, NSDictionary* params, bool allowNone)
{
    if (![model.groupsRevision isEqual:params[@"revision"]])
    {
        return @"Groups have changed. Refresh and try again.";
    }
    NSNumber* index = params[@"group"];
    if (!integer(index) || (!(allowNone && index.integerValue == -1) && [model rowValueForIndex:index.integerValue] < 0))
    {
        return @"Unknown native group.";
    }
    return nil;
}

// Run after the native allowlist and tree limits. Remote comparisons must
// have a string operand and a modifier appropriate for the selected field.
inline bool validRule(NSPredicate* predicate)
{
    if ([predicate isKindOfClass:NSCompoundPredicate.class])
    {
        NSArray* children = [(NSCompoundPredicate*)predicate subpredicates];
        for (NSPredicate* child in children)
        {
            if (!validRule(child))
            {
                return false;
            }
        }
        return children.count != 0;
    }
    NSComparisonPredicate* comparison = (NSComparisonPredicate*)predicate;
    NSString* field = comparison.leftExpression.keyPath;
    bool const collection = [field isEqual:@"flatFileList.name"] || [field isEqual:@"allTrackersFlat"];
    NSString* value = comparison.rightExpression.constantValue;
    if (![value isKindOfClass:NSString.class] || !value.length || value.length > 512 ||
        collection == (comparison.comparisonPredicateModifier == NSDirectPredicateModifier))
    {
        return false;
    }
    return comparison.predicateOperatorType != NSMatchesPredicateOperatorType ||
        [NSRegularExpression regularExpressionWithPattern:value options:0 error:nil] != nil;
}

// Called only on the main queue. A nil return means success.
inline NSString* change(GroupsController* model, NSArray<Torrent*>* torrents, NSDictionary* params)
{
    NSString* action = params[@"action"];
    if (![action isKindOfClass:NSString.class])
    {
        return @"Missing group action.";
    }
    bool const create = [action isEqualToString:@"create"];
    bool const assign = [action isEqualToString:@"assign"];
    if (create)
    {
        if (![model.groupsRevision isEqual:params[@"revision"]])
        {
            return @"Groups have changed. Refresh and try again.";
        }
    }
    else if (NSString* error = validateGroup(model, params, assign))
    {
        return error;
    }
    NSInteger index = create ? -1 : [params[@"group"] integerValue];
    if (assign)
    {
        NSArray* hashes = params[@"hashes"];
        if (![hashes isKindOfClass:NSArray.class] || hashes.count == 0 || hashes.count > torrents.count)
        {
            return @"Select one or more torrents.";
        }
        NSMutableDictionary<NSString*, Torrent*>* lookup = [NSMutableDictionary dictionary];
        for (Torrent* torrent in torrents)
        {
            lookup[torrent.hashString.lowercaseString] = torrent;
        }
        NSMutableArray<Torrent*>* targets = [NSMutableArray array];
        for (NSString* hash in hashes)
        {
            if (![hash isKindOfClass:NSString.class] || !lookup[hash.lowercaseString])
            {
                return @"Torrent list has changed. Refresh and try again.";
            }
            [targets addObject:lookup[hash.lowercaseString]];
            [lookup removeObjectForKey:hash.lowercaseString];
        }
        for (Torrent* torrent in targets)
        {
            [torrent setGroupValue:index determinationType:TorrentDeterminationUserSpecified];
        }
        return nil;
    }
    if ([action isEqualToString:@"delete"])
    {
        [model removeGroupWithRowIndex:[model rowValueForIndex:index]];
        return nil;
    }
    if ([action isEqualToString:@"move"])
    {
        NSNumber* position = params[@"position"];
        if (!integer(position) || position.integerValue < 0 || position.integerValue >= model.numberOfGroups)
        {
            return @"Invalid group position.";
        }
        [model moveGroupAtRow:[model rowValueForIndex:index] toRow:position.integerValue];
        return nil;
    }
    if (!create && ![action isEqualToString:@"update"])
    {
        return @"Unknown group action.";
    }
    NSString* name = params[@"name"];
    NSColor* color = parseColor(params[@"color"]);
    id directory = params[@"directory"];
    if (![name isKindOfClass:NSString.class] || name.length > 128 ||
        [name stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet].length == 0 ||
        [name rangeOfCharacterFromSet:NSCharacterSet.controlCharacterSet].location != NSNotFound || !color ||
        (directory != NSNull.null && !validDirectory(directory)))
    {
        return @"Invalid group name, color or directory.";
    }
    id schema = params[@"rule"];
    NSNumber* automatic = params[@"automatic"];
    NSPredicate* rule = nil;
    if (schema)
    {
        if (![automatic isKindOfClass:NSNumber.class] || CFGetTypeID((__bridge CFTypeRef)automatic) != CFBooleanGetTypeID())
        {
            return @"Expected a rule enable flag.";
        }
        if (schema != NSNull.null)
        {
            rule = [GroupsController validatedRule:schema];
            if (!rule || !validRule(rule))
            {
                return @"Invalid automatic group rule.";
            }
        }
        else if (automatic.boolValue)
        {
            return @"Missing automatic group rule.";
        }
    }
    if (create)
    {
        [model addNewGroup];
        index = [model indexForRow:model.numberOfGroups - 1];
    }
    if (directory != NSNull.null)
    {
        [model setCustomDownloadLocation:directory forIndex:index];
    }
    [model setUsesCustomDownloadLocation:directory != NSNull.null forIndex:index];
    if (create || ![hexColor([model colorForIndex:index]) isEqualToString:params[@"color"]])
    {
        [model setColor:color forIndex:index];
    }
    if (schema)
    {
        [model setAutoAssignRules:rule forIndex:index];
        [model setUsesAutoAssignRules:automatic.boolValue forIndex:index];
    }
    [model setName:name forIndex:index];
    return nil;
}
} // namespace MacGroups
