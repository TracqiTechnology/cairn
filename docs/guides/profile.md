# Profile and Preferences

## Overview

Cairn keeps two things about the person it works for, and `cairn_profile` reads both:

- **The profile**: a free-form JSON object in `~/.cairn/profile.json`, for stable facts such as a name, working style or tooling defaults.
- **Preferences**: memories of type `user_preference`. They are stored like any other memory, so they are searched, ranked and scoped the same way.

The profile is plain JSON on disk. It is not encrypted and there is no per-field access control, so do not put credentials or personal identifiers in it.

## Reading the Profile

```
cairn_profile()
```

Returns the contents of `profile.json`. Up to 20 recent `user_preference` memories are added under `preferences_from_memory`. If nothing is stored yet, the reply says so.

## Updating the Profile

```
cairn_profile(action="update", update={"name": "Sam", "editor": "neovim", "review_style": "terse"})
```

The `update` object is merged into the existing profile: keys you pass overwrite the same keys, and every other key is kept. Nested objects are replaced whole, not merged. `action="update"` needs an `update` object. The file is written atomically.

## Listing Preferences

```
cairn_profile(action="list_preferences")
```

Lists the stored `user_preference` memories (up to 100) with their ids and creation dates.

## Storing a Preference

Preferences are memories, so store one with `cairn_store`:

```
cairn_store(content="Prefers small, reviewable commits", event_type="user_preference")
```

`user_preference` memories have priority 5 and never expire. They are surfaced by `cairn_query` and by the session hooks like any other memory. To change or remove one, use `cairn_memory` with `action="edit"` or `action="delete"` and the memory id from `list_preferences`.

## Scoping to an Entity

To keep preferences for different clients or projects apart, pass `entity_id` to `cairn_store` and to `cairn_query`. A query with an `entity_id` returns only memories stored with that same id. See the [memory guide](memory.md).

## Notes

- `cairn_welcome` suggests calling `cairn_profile()` when the profile is empty.
- The profile lives under `CAIRN_HOME` (default `~/.cairn`), so a separate home gives a separate profile.
- The tool is also reachable through `cairn_call(tool="cairn_profile", args={...})` in condensed mode. See the [MCP tool reference](../reference/mcp-tools.md).
