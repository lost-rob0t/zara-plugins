# zara-chat-import

Import your chat exports (ChatGPT, Claude, Discord, opencode) into Zara's
memory with an explicit consent gate, then search, fetch, and revoke them.
This is the service-plugin delivery of the chat-import epic: the importer
ships in the default install set and talks to memory only through Zara's
MemoryManager.

## Tools

| Tool | Purpose |
| --- | --- |
| `chat_import.import` | Preview or import a chat export archive |
| `chat_import.search` | Dated, cited hits across personal + social surfaces |
| `chat_import.fetch` | Re-read one conversation from the registered archive |
| `chat_import.status` | Per-source store summaries + plugin manifest |
| `chat_import.forget` | Purge one source (or channel) and clean the manifest |

### Consent gate

`chat_import.import` runs as a dry-run preview by default: conversation
count, real date window, model eras, the masked account email when the
export carries one, and per-conversation rows marking `do-not-remember`
flags and your exclusions. **Nothing is stored** unless you pass
`dry_run=false` AND `consent=true`. Real runs route records by scope:
personal conversations into imported memory (`apply_imported_records`,
`source` = provider id) and social conversations into the consented social
corpus (`apply_social_records` with the configured author identity mapping —
the manager re-checks consent against `[memory]` and fails closed).

### Search, fetch, forget

`chat_import.search` returns cited hits: text with a `(YYYY-MM-DD)` date
suffix plus `source` / `conversation_id` / `export_sha`, so a hit can be
cited and then fetched. Social hits are always speaker-attributed. A
`source` filter over-fetches a bounded window (`k * 4`) before trimming to
`k`, so matches that rank beyond the naive first window still fill the
result — the manager-side retrieval API cannot filter by source directly.

`chat_import.fetch` never paraphrases from memory: it re-parses the
registered archive with the provider and renders that conversation's record
verbatim (title, distilled record text, role census, real timestamps,
`export_sha`). `chat_import.forget` previews what a purge would remove
until `consent=true`, then calls `delete_by_source` (optionally scoped to
one channel) and cleans the plugin manifest. Live memories are never
touched by imports or purges.

## Configuration

Plugin settings live in Zara's config under `[plugins.zara-chat-import]`:

```toml
[plugins.zara-chat-import]
enabled = true

[plugins.zara-chat-import.social_author_ids_by_conversation]
"chan-id" = ["author-id"]

# Fallback identity for social conversations without a specific entry:
# default_social_author_ids = ["author-id"]
```

Social conversations without any configured identity are refused before
anything is stored (fail closed); author ids must also be opted in under
`[memory]` (`social_own_author_ids` / `social_allowed_author_ids` /
`social_allowed_author_ids_by_channel`) — that manager-side consent gate is
the enforcement point and defaults to empty.

## Private state

All plugin state is XDG-private under
`$XDG_CONFIG_HOME/zarathushtra/plugins/chat-import/` (falling back to
`~/.config/...`): `manifest.json` records import runs, the archive path
registry (what `fetch` re-reads), and partial purges. Writes are atomic with
owner-only permissions. Nothing is written to Zara's root config or
diagnostics, and the plugin performs no network access and never touches
chromadb directly.

## Install

```sh
nix build github:lost-rob0t/zara-plugins#zara-chat-import
```

Home-manager users with `zara.plugins.enableAll = true` (or the plugin added
to `zara.plugins.registry`) get the discovery entrypoint and runtime library
linked automatically from the registry entry.

## Tests

```sh
python3 -m unittest discover -s plugins/zara-chat-import/test -t plugins/zara-chat-import/test
```

The suite is deterministic and standard-library only; the real-Zara
integration tests skip cleanly when a Zara checkout is not available
(`ZARA_REPO` environment variable or conventional locations).
