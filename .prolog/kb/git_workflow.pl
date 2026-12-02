% Durable, verified project knowledge for the zara-plugins repository.
% Loaded via index.pl. Facts here are reusable knowledge, not task journals.

plugin_layout(
  [structure('plugins/<name>/{zara-plugin,lib,test,prolog,README.md}'),
   registry('every plugin directory needs a plugins.json entry; validator pins name/version/api_version/description against PluginMetadata in the entrypoint source'),
   compat('scripts/zara_compat.py imports each entrypoint against a pinned Zara source; description drift between registry and metadata fails the compatibility gate')]).

lib_gitignore_gotcha('lib/ is gitignored repo-wide as a Python artifact pattern; plugin lib modules are tracked via git add -f (existing tracked zara-coding/zara-github lib files prove the pattern)').

nix_source_snapshot_gotcha('nix flake checks build from tracked files only (src = self of the git tree); untracked new modules vanish from compatibility and test gates until committed').

prolog_dict_json_semantics(
  [keys('atom_json_dict/2 produces atom dict keys from JSON objects; string values stay strings'),
   empty_dicts('bare {} is a curly term, not a dict; empty dicts must be tagged, e.g. policy{}'),
   merge('put_dict(Source, Old, Merged) gives Source precedence over Old'),
   building('atomic_list_concat over string parts builds joined strings for branch names and paths')]).

swipl_argv_gotcha('current_prolog_flag(argv) yields atoms; string literals in argv pattern matches never unify - convert with atom_string/2 before JSON output').

workflow_policy_design(
  [separation('Python observes bounded repository facts; the Prolog policy module decides verdicts; Python executes with identity proofs and rollback'),
   kb_integration('git_policy/2 facts from a repository .prolog/kb are parsed by a closed textual reader and passed into policy as data, never consulted as code; unknown keys and malformed facts fail closed'),
   backend_seam('one goal surface, two environments: canonical Prolog-RLM checkout when configured and ready, else a plugin-shipped native shim; the policy KB is identical in both'),
   enforcement('worktree-required work on primary checkouts, protected-branch and detached-head guards, policy-derived linked worktrees with rollback, per-host sync with staleness guard, host-routed PRs')]).

house_host_routing('origin at git.starintel.actor classifies as tea; github.com classifies as gh; a dual-host repository syncs both remotes at end of work when auto_sync policy is enabled or the caller forces it').

verifier_flow('nix flake check needs committed files, so the TDD gate order is: unittest + registry + compat on the live tree, commit, then prolog-verify init --force at the new head, re-require, re-observe all gates, check').
