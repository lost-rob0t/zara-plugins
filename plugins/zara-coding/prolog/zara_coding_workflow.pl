:- module(zara_coding_workflow, [workflow_verdict/2]).

:- use_module(library(lists)).
:- use_module(library(apply)).

default_policy(policy{
    worktrees_required: true,
    protected_branches: ["main", "master"],
    branch_prefix: "",
    auto_sync: false,
    worktree_root: ".worktrees",
    sync_remotes: []
}).

workflow_verdict(Ctx, Verdict) :-
    catch(dispatch(Ctx, Verdict0), _Error, true),
    (   var(Verdict0)
    ->  Verdict = policy{decision:"deny", reasons:["internal-policy-error"], plan:policy{}}
    ;   Verdict = Verdict0
    ),
    !.
workflow_verdict(_, policy{decision:"deny", reasons:["internal-policy-error"], plan:policy{}}).

dispatch(Ctx, Verdict) :-
    get_dict(op, Ctx, Op),
    op_verdict(Op, Ctx, Verdict),
    !.
dispatch(_, policy{decision:"deny", reasons:["unsupported-operation"], plan:policy{}}).

op_verdict("work", Ctx, Verdict) :-
    work_verdict(Ctx, Verdict).
op_verdict("sync", Ctx, Verdict) :-
    sync_verdict(Ctx, Verdict).
op_verdict("pr", Ctx, Verdict) :-
    pr_verdict(Ctx, Verdict).
op_verdict("worktree_ensure", Ctx, Verdict) :-
    ensure_verdict(Ctx, Verdict).
op_verdict(_, _, policy{decision:"deny", reasons:["unsupported-operation"], plan:policy{}}).

work_verdict(Ctx, Verdict) :-
    effective_policy(Ctx, Policy),
    work_reasons(Policy, Ctx, Reasons),
    finish_verdict(Reasons, policy{}, Verdict).

work_reasons(Policy, Ctx, Reasons) :-
    worktree_reasons(Policy, Ctx, R1),
    branch_reasons(Policy, Ctx, R2),
    append(R1, R2, Reasons).

worktree_reasons(Policy, Ctx, Reasons) :-
    (   worktrees_required(Policy, Ctx)
    ->  Reasons = ["worktree-required"]
    ;   Reasons = []
    ).

worktrees_required(Policy, Ctx) :-
    get_dict(worktrees_required, Policy, true),
    get_dict(worktree_role, Ctx, "primary").

branch_reasons(Policy, Ctx, Reasons) :-
    (   get_dict(branch, Ctx, Branch),
        attached_branch(Branch)
    ->  (   protected_branch(Policy, Branch)
        ->  Reasons = ["protected-branch"]
        ;   Reasons = []
        )
    ;   Reasons = ["detached-head"]
    ).

sync_verdict(Ctx, Verdict) :-
    effective_policy(Ctx, Policy),
    sync_targets(Ctx, Policy, Targets),
    sync_reasons(Policy, Ctx, Targets, Reasons),
    finish_verdict(Reasons, policy{targets:Targets}, Verdict).

sync_reasons(Policy, Ctx, Targets, Reasons) :-
    (   Targets == []
    ->  R1 = ["no-sync-remote"]
    ;   R1 = []
    ),
    (   get_dict(branch, Ctx, Branch),
        protected_branch(Policy, Branch)
    ->  R2 = ["protected-branch"]
    ;   R2 = []
    ),
    (   get_dict(dirty, Ctx, true)
    ->  R3 = ["uncommitted-changes"]
    ;   R3 = []
    ),
    auto_gate(Policy, Ctx, R4),
    append([R1, R2, R3, R4], Reasons).

auto_gate(Policy, Ctx, Reasons) :-
    (   request_flag(Ctx, force, true)
    ->  Reasons = []
    ;   get_dict(auto_sync, Policy, true)
    ->  Reasons = []
    ;   Reasons = ["auto-sync-disabled"]
    ).

sync_targets(Ctx, Policy, Targets) :-
    get_dict(remotes, Ctx, Remotes),
    include(hosted_remote, Remotes, Hosted),
    (   get_dict(sync_remotes, Policy, Filter),
        Filter \== []
    ->  include(named_remote(Filter), Hosted, Selected)
    ;   Selected = Hosted
    ),
    maplist(remote_name, Selected, Targets).

pr_verdict(Ctx, Verdict) :-
    effective_policy(Ctx, Policy),
    pr_route(Ctx, Route),
    pr_reasons(Policy, Ctx, Route, Reasons),
    pr_plan(Route, Plan),
    finish_verdict(Reasons, Plan, Verdict).

pr_reasons(Policy, Ctx, Route, Reasons) :-
    worktree_reasons(Policy, Ctx, R1),
    branch_reasons(Policy, Ctx, R2),
    upstream_reasons(Ctx, Route, R3),
    route_reasons(Route, R4),
    append([R1, R2, R3, R4], Reasons).

pr_route(Ctx, Route) :-
    (   pr_route_ok(Ctx, Route0)
    ->  Route = ok(Route0)
    ;   pr_route_error(Ctx, Reason)
    ->  Route = bad(Reason)
    ;   Route = bad("no-host-remote")
    ).

pr_route_ok(Ctx, route{cli:Host, remote:Name}) :-
    hosted_remotes(Ctx, Hosted),
    request_text(Ctx, host, Requested),
    route_for_host(Hosted, Requested, Host, Name).

route_for_host(Hosted, "", Host, Name) :-
    Hosted = [Remote],
    remote_host(Remote, Host),
    remote_name(Remote, Name).
route_for_host(Hosted, Requested, Requested, Name) :-
    Requested \== "",
    memberchk(Requested, ["tea", "gh"]),
    member(Remote, Hosted),
    remote_host(Remote, Requested),
    remote_name(Remote, Name).

pr_route_error(Ctx, "no-host-remote") :-
    hosted_remotes(Ctx, []).
pr_route_error(Ctx, "ambiguous-host") :-
    hosted_remotes(Ctx, Hosted),
    length(Hosted, Count),
    Count > 1,
    request_text(Ctx, host, "").
pr_route_error(Ctx, "host-not-present") :-
    hosted_remotes(Ctx, Hosted),
    request_text(Ctx, host, Requested),
    Requested \== "",
    \+ (member(Remote, Hosted), remote_host(Remote, Requested)).

hosted_remotes(Ctx, Hosted) :-
    get_dict(remotes, Ctx, Remotes),
    include(hosted_remote, Remotes, Hosted).

upstream_reasons(Ctx, Route, Reasons) :-
    (   Route = ok(RouteDict),
        get_dict(remote, RouteDict, Remote),
        get_dict(upstream_remote, Ctx, UpstreamRemote),
        UpstreamRemote == Remote,
        get_dict(upstream_branch, Ctx, UpstreamBranch),
        UpstreamBranch \== ""
    ->  Reasons = []
    ;   Reasons = ["branch-not-pushed"]
    ).

route_reasons(ok(_), []).
route_reasons(bad(Reason), [Reason]).

pr_plan(ok(Route), Plan) :-
    get_dict(cli, Route, Cli),
    get_dict(remote, Route, Remote),
    Plan = policy{cli:Cli, remote:Remote}.
pr_plan(bad(_), policy{}).

ensure_verdict(Ctx, Verdict) :-
    effective_policy(Ctx, Policy),
    request_text(Ctx, name, Name),
    ensure_plan(Policy, Ctx, Name, Plan),
    ensure_reasons(Policy, Ctx, Name, Reasons),
    finish_verdict(Reasons, Plan, Verdict).

ensure_plan(Policy, Ctx, Name, Plan) :-
    get_dict(primary_root, Ctx, PrimaryRoot),
    get_dict(worktree_root, Policy, WorktreeRoot),
    ensure_branch(Policy, Name, Branch),
    atomic_list_concat([PrimaryRoot, WorktreeRoot, Name], '/', TargetAtom),
    atom_string(Target, TargetAtom),
    Plan = policy{branch:Branch, target:Target}.

ensure_branch(Policy, Name, Branch) :-
    get_dict(branch_prefix, Policy, Prefix),
    (   Prefix == ""
    ->  Branch = Name
    ;   atomic_list_concat([Prefix, Name], BranchAtom),
        atom_string(Branch, BranchAtom)
    ).

ensure_reasons(Policy, Ctx, Name, Reasons) :-
    (   Name == ""
    ->  R0 = ["invalid-name"]
    ;   R0 = []
    ),
    ensure_branch(Policy, Name, Branch),
    (   protected_branch(Policy, Branch)
    ->  R1 = ["protected-branch"]
    ;   R1 = []
    ),
    (   branch_known(Ctx, existing_branches, Branch)
    ->  R2 = ["branch-exists"]
    ;   R2 = []
    ),
    (   branch_known(Ctx, checked_out_branches, Branch)
    ->  R3 = ["branch-checked-out"]
    ;   R3 = []
    ),
    append([R0, R1, R2, R3], Reasons).

effective_policy(Ctx, Policy) :-
    default_policy(Base),
    policy_layer(Ctx, config_policy, Config),
    policy_layer(Ctx, kb_policy, KB),
    put_dict(Config, Base, WithConfig),
    put_dict(KB, WithConfig, Policy).

policy_layer(Ctx, Key, Layer) :-
    (   get_dict(Key, Ctx, Raw),
        is_dict(Raw)
    ->  Layer = Raw
    ;   Layer = policy{}
    ).

protected_branch(Policy, Branch) :-
    get_dict(protected_branches, Policy, Branches),
    memberchk(Branch, Branches).

attached_branch(Branch) :-
    Branch \== "",
    Branch \== "DETACHED".

hosted_remote(Remote) :-
    remote_host(Remote, Host),
    memberchk(Host, ["tea", "gh"]).

remote_host(Remote, Host) :-
    get_dict(host, Remote, Host),
    memberchk(Host, ["tea", "gh", "unclassified"]).

remote_name(Remote, Name) :-
    get_dict(name, Remote, Name).

named_remote(Filter, Remote) :-
    remote_name(Remote, Name),
    memberchk(Name, Filter).

branch_known(Ctx, Key, Branch) :-
    get_dict(Key, Ctx, Branches),
    memberchk(Branch, Branches).

request_flag(Ctx, Key, Value) :-
    get_dict(request, Ctx, Request),
    is_dict(Request),
    get_dict(Key, Request, Value).

request_text(Ctx, Key, Value) :-
    get_dict(request, Ctx, Request),
    is_dict(Request),
    get_dict(Key, Request, Value),
    text(Value).

text(Value) :-
    string(Value).
text(Value) :-
    atom(Value).

finish_verdict([], Plan, policy{decision:"allow", reasons:[], plan:Plan}) :- !.
finish_verdict(Reasons, Plan, policy{decision:"deny", reasons:Reasons, plan:Plan}).
