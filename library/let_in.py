# -*- coding: utf-8 -*-
"""WHETHER THIS COMPUTER LETS ANOTHER COMPUTER IN (2026-12-19): one fact of the machine - does a connection from another computer reach
a program listening at a TCP port - the same question for any port and any program. Its layer is the machine's firewall, which is the
owner's setting alone: this module only READS it (one PowerShell call, read-only), and never creates, changes or removes a rule.

  judged(facts, port, program) -> {"kept_out": True | False | None, "words"}     PURE: the firewall's facts as data
      True    derived: on EVERY profile a connected network is on, the firewall is on and either an enabled inbound BLOCK rule covers TCP
              at the port for every remote address (for any program or this one), or the profile blocks by default and no enabled inbound
              allow rule covers the port for the program (or the profile ignores allow rules) - and no allow rule overrides a block.
      False   let in: a profile with its firewall off (or off on that network), a profile that allows by default, or an allow rule that
              covers the port for the program - named by its display name.
      None    not known: anything not read or not understood (a failed call, a value the judge does not model, a rule it cannot place where
              that rule could change the answer) - the reason in words. Never "kept out" by default, never "let in" by one.

A RULE IS PLACED WHEN EVERY PART THAT DECIDES IT WAS READ AND UNDERSTOOD (its profiles, program, protocol, port; a block rule's scope and
whether it is in force; an allow rule's override) - block and allow alike. One part that says "not this port, program or profile" is enough
to leave it out, whatever else was not read. An unplaced rule could be either thing, and the answer is the one that holds BOTH ways:
      an allow rule that overrides blocks, placed                          let in      nothing passes it
      a whole block, and an unplaced allow whose override was not read     not known   it could pass the block
      a whole block, and any other unplaced rule                           kept out    neither a block nor an allow that obeys blocks changes it
      no whole block, something lets in, an unplaced block                 not known   it could be the whole block
      no whole block, something lets in, no unplaced block                 let in
      no whole block, nothing lets in, an unplaced allow                   not known   it could let in
      no whole block, nothing lets in, an unplaced block at most           kept out    the default blocks already
An unplaced rule whose action was not understood counts as both a block and an allow.

  read(port, program) -> the facts, read from the ACTIVE policy store (the sum of every store: group policy's rules count). A READ IS ONE
      MOMENT'S FACTS, WHOLE, OR IT IS NONE: every rule listed has its program, every rule of this program or of any has its six filters, and
      the listing taken again after the filters is the one taken before them. A take that is not so is taken again, whole, within
      READ_TIMEOUT_S; with none whole by then the read raises, naming what was missing
  asked(port, program) -> judged(read(...)) with what the read cost ("secs"); a read that fails is not known, never kept out; a read
      begun ends in an answer within ENDS_WITHIN_S (its PowerShell is ended at READ_TIMEOUT_S)
  record_file() -> THE FLIGHT RECORD, a rolling log (fileio.append_line) under this instance's state: one JSON line for every answer that is
      not kept out, with the very facts judged (judged(line["facts"], line["port"], line["program"]) gives the answer again) or the failure's
      words, and one for every take that was not whole, with what was missing. Firewall rules' names and filters: the machine's, never in git

What the values mean is Microsoft's own (Set-NetFirewallProfile, learn.microsoft.com/powershell/module/netsecurity/set-netfirewallprofile):
DefaultInboundAction Block "blocks inbound network traffic that does not match an inbound rule", Allow "allows all inbound network traffic,
whether or not it matches an inbound rule"; NotConfigured is "valid only when configuring a Group Policy Object" - the computer's default is
Block, and the active store says the value in force (read on this machine: the local store says NotConfigured, the active store Block), so a
NotConfigured read from the active store is not understood. AllowInboundRules False: "all inbound firewall rules are ignored"; AllowLocalFirewall
Rules False: "the firewall rules defined by the local administrator are ignored". DisabledInterfaceAliases: "interfaces on which firewall
settings are excluded". A block rule wins over an allow rule unless the allow rule overrides block rules (its security filter).
A rule of an app package (its Package) applies to that package's processes alone; the listener is a program of no package, so such a rule is
neither side (seen on this machine: WebViewHost's allow rule for any program, any port).

  python library/let_in.py              the rig: the judge on facts written by hand, the reader on a stand-in for PowerShell
"""
import json
import ntpath
import os
import subprocess
import sys
import time
from pathlib import Path

import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
import fileio  # noqa: E402
import paths  # noqa: E402
import scratch  # noqa: E402

PROFILES = ("Domain", "Private", "Public")
CATEGORY = {"Public": "Public", "Private": "Private", "DomainAuthenticated": "Domain"}   # a connected network's category -> the profile that judges it
READ_TIMEOUT_S = 90                                  # A READ'S WHOLE TIME, every take of it together: a take's PowerShell is ended when it is used up (subprocess.run's timeout: not known)
FILTERS = {"port": ("protocol", "local_ports"), "address": ("remote_addresses", "local_addresses"), "service": ("service",), "interface type": ("interface_types",),
           "interface": ("interfaces",), "security": ("override_block",)}   # each filter query -> the parts of a rule only it answers
LISTED = ("id", "action", "profiles", "status", "source")   # the parts of a rule its listing answers
IN_FORCE = {"OK": True, "Inactive": False, "Error": False}   # a rule's status -> whether it is in force; any other word (Unknown, Degraded: in part) is not placed
ENDS_WITHIN_S = READ_TIMEOUT_S + 15                  # A READ BEGUN ENDS IN AN ANSWER WITHIN THIS: its timeout, then its PowerShell ended; a reader that
                                                     # holds a read under way longer says not known (gateway.Owner._see_machine), never waits on


def _program(path):
    """A rule's program as the firewall compares it: 'any', or the path in one case and one separator."""
    t = str(path or "").strip()
    if t.lower() == "any":
        return "any"
    return ntpath.normcase(ntpath.normpath(t)) if t else ""


def _anys(v):
    """A filter's list read as written ("Any" alone is everyone)."""
    if v is None:
        return None
    if isinstance(v, str):
        return [v]
    return [str(x) for x in v]


def _had(v):
    """Whether a part was read at all: nothing, an empty word and a list of empty words are no answer (every part has a word for "no limit")."""
    return v is not None and any(x.strip() for x in _anys(v if isinstance(v, (str, list, tuple)) else str(v)))


def _is_any(v):
    """True ("Any" alone), False (narrower), None (not read)."""
    if not _had(v):
        return None
    vs = _anys(v)
    return len(vs) == 1 and vs[0].lower() == "any"


def _all(parts):
    """Every part holds: False when one is known not to, None when one is not known, else True."""
    parts = list(parts)
    if any(p is False for p in parts):
        return False
    return None if any(p is None for p in parts) else True


def _profiles(text):
    """The profiles a rule names -> a set, or None when the words are not the firewall's."""
    t = str(text or "").strip()
    if t.lower() == "any":
        return set(PROFILES)
    got = {w.strip() for w in t.split(",") if w.strip()}
    return got if got and got <= set(PROFILES) else None


def _covers_port(ports, port):
    """True (the port is among them), False (it is not), None (a keyword the judge does not place)."""
    if not _had(ports):
        return None
    vs = _anys(ports)
    unknown = False
    for v in vs:
        w = v.strip()
        if w.lower() == "any":
            return True
        lo, sep, hi = w.partition("-")
        if w.isdigit():
            if int(w) == port:
                return True
        elif sep and lo.strip().isdigit() and hi.strip().isdigit():
            if int(lo) <= port <= int(hi):
                return True
        else:
            unknown = True
    return None if unknown else False


def _covers_tcp(protocol):
    if not _had(protocol):
        return None
    return str(protocol).strip().lower() in ("any", "tcp", "6")


def _filters_of(r):
    f = r.get("filters")
    return f if isinstance(f, dict) else {}


def _bears(r, P, port, program):
    """Whether the rule is about TCP at the port for the program on profile P: True, False (one part says it is not), None (not known)."""
    ps, prog, f = _profiles(r.get("profiles")), _program(r.get("program")), _filters_of(r)
    return _all((None if ps is None else P in ps,
                 not r.get("package"),                         # an app package's rule applies to that package's processes alone, and the listener is a program of no package
                 prog in ("any", program) if prog else None,
                 _covers_tcp(f.get("protocol")), _covers_port(f.get("local_ports"), port)))


def _for_everyone(r, local):
    """Whether a block rule is in force and keeps every computer out, whatever it is about: True, False (narrower, or not in force), None."""
    f, source = _filters_of(r), r.get("source")
    merged = {"True": True, "False": False}.get(local) if source == "Local" else (True if _had(source) else None)   # a local rule counts only where local rules are merged
    return _all([IN_FORCE.get(str(r.get("status"))), merged] + [_is_any(f.get(k)) for k in ("remote_addresses", "local_addresses", "interface_types", "interfaces", "service")]
                + [True if f.get(k) == "" else _is_any(f.get(k)) for k in ("local_user", "remote_user", "remote_machine")])   # an empty user is no limit


def _unplaced(r, port):
    """An unplaced rule, named with what was not read or not understood."""
    f, why = _filters_of(r), []
    if _profiles(r.get("profiles")) is None:
        why.append("its profiles read %r" % r.get("profiles"))
    if not _program(r.get("program")):
        why.append("its program was not read")
    if not f:
        why.append("its filters were not read")
    else:
        why += ["its %s filter was not read" % q for q, parts in FILTERS.items() if not all(_had(f.get(k)) for k in parts)]
        if _had(f.get("local_ports")) and _covers_port(f["local_ports"], port) is None:
            why.append("its ports read %s" % ", ".join(_anys(f["local_ports"])))
    if r.get("action") not in ("Allow", "Block"):
        why.append("its action reads %r" % r.get("action"))
    if r.get("action") != "Allow" and str(r.get("status")) not in IN_FORCE:
        why.append("its status reads %r" % r.get("status"))
    return "%s (%s)" % (_named(r), ", ".join(why) or "whether it is in force for everyone was not understood")


def _named(r):
    return "'%s'" % (r.get("display") or r.get("id") or "a rule with no name")


def _profile_verdict(prof, aliases, rules, port, program):
    """One active profile -> (kept_out, words)."""
    P = prof["name"]
    on = str(prof.get("enabled"))
    if on == "False":
        return False, "the firewall is off for this computer's %s networks" % P
    if on != "True":
        return None, "whether the firewall is on for %s networks reads %r" % (P, on)
    if prof.get("disabled_interfaces") is None:
        return None, "which networks the firewall is turned off for was not read for %s networks" % P
    off_on = sorted(set(_anys(prof.get("disabled_interfaces"))) & set(aliases))
    if off_on:
        return False, "the firewall is turned off for the network %s" % ", ".join(off_on)
    local = str(prof.get("allow_local_rules"))
    blocks, allows, unplaced = [], [], []
    for r in rules:
        action, bears = r.get("action"), _bears(r, P, port, program)
        if action == "Block":
            bears = _all((bears, _for_everyone(r, local)))     # a block counts only when it keeps everyone out
        if bears is None or (bears and action not in ("Allow", "Block")):
            unplaced.append(r)
        elif bears:
            (blocks if action == "Block" else allows).append(r)   # an allow counts whatever narrower scope it has: it may let some computer in
    past = lambda r: _filters_of(r).get("override_block")      # whether an allow rule passes a block: True, False, None (not read)
    not_placed = lambda rs: "; ".join(_unplaced(r, port) for r in rs[:3])
    overrides = [r for r in allows if past(r) is True]
    may_pass = [r for r in unplaced if r.get("action") != "Block" and past(r) is not False] + [r for r in allows if past(r) is None]
    may_block = [r for r in unplaced if r.get("action") != "Allow"]
    may_allow = [r for r in unplaced if r.get("action") != "Block"]
    rules_on = str(prof.get("allow_inbound_rules"))
    default = str(prof.get("default_inbound"))
    if rules_on not in ("True", "False"):
        return None, "whether %s networks obey their rules reads %r" % (P, rules_on)
    if default not in ("Block", "Allow"):
        return None, "what %s networks do with what no rule names reads %r" % (P, default)
    if rules_on == "False":
        if default == "Block":
            return True, "%s networks ignore every rule and block what comes in" % P
        return False, "%s networks ignore every rule and let in what comes in" % P
    if overrides:
        return False, "on %s networks the rule %s lets this program in past any block" % (P, _named(overrides[0]))
    if blocks:
        if may_pass:
            return None, "on %s networks the rule %s blocks the port, and these could pass it: %s" % (P, _named(blocks[0]), not_placed(may_pass))
        return True, "on %s networks the rule %s blocks the port" % (P, _named(blocks[0]))
    if may_block and (default == "Allow" or allows):
        return None, "on %s networks these could block the port and could not be placed: %s" % (P, not_placed(may_block))
    if default == "Allow":
        return False, "%s networks let in what no rule blocks, and no rule blocks the port for everyone" % P
    if allows:
        allows.sort(key=lambda r: _program(r.get("program")) != program)   # the rule of this very program named first
        return False, "on %s networks the rule %s lets this program in" % (P, _named(allows[0]))
    if may_allow:
        return None, "on %s networks no rule blocks the port, and these could not be placed: %s" % (P, not_placed(may_allow))
    return True, "%s networks block what no rule lets in, and no rule lets this program in at the port" % P


def judged(facts, port, program):
    """THE JUDGE (pure): the firewall's facts as read (read()), the TCP port and the program that listens at it -> {"kept_out", "words"}."""
    if not isinstance(facts, dict):
        return {"kept_out": None, "words": "this computer's firewall was not read"}
    profiles = {p.get("name"): p for p in facts.get("profiles") or [] if isinstance(p, dict)}
    nets = [n for n in facts.get("networks") or [] if isinstance(n, dict)]
    rules = [r for r in facts.get("rules") or [] if isinstance(r, dict)]
    if facts.get("rules") is None:
        return {"kept_out": None, "words": "this computer's firewall rules were not read"}
    if not nets:
        return {"kept_out": None, "words": "no connected network was read"}
    active = {}
    for n in nets:
        P = CATEGORY.get(str(n.get("category")))
        if P is None:
            return {"kept_out": None, "words": "the network %s is of a kind not understood (%r)" % (n.get("alias"), n.get("category"))}
        active.setdefault(P, []).append(str(n.get("alias")))
    prog = _program(program)
    if not prog or prog == "any":
        return {"kept_out": None, "words": "the program that listens is not known"}
    said = {}
    for P in sorted(active):
        if P not in profiles:
            said[P] = (None, "the %s profile was not read" % P)
            continue
        said[P] = _profile_verdict(dict(profiles[P], name=P), active[P], rules, port, prog)
    let = [w for k, w in said.values() if k is False]
    unknown = [w for k, w in said.values() if k is None]
    if let:
        return {"kept_out": False, "words": "this computer's firewall lets other computers in at port %d: %s" % (port, "; ".join(let))}
    if unknown:
        return {"kept_out": None, "words": "whether this computer's firewall keeps other computers out at port %d is not known: %s" % (port, "; ".join(unknown))}
    return {"kept_out": True, "words": "this computer's firewall keeps other computers out at port %d: %s" % (port, "; ".join(w for _k, w in said.values()))}


# ---- the read: PowerShell, read-only, JSON out ------------------------------------------------------------------------------------
_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$want = [Environment]::GetEnvironmentVariable('LET_IN_PROGRAM')
function Norm($p) { if ("$p" -eq 'Any') { return 'any' } return ([Environment]::ExpandEnvironmentVariables("$p")).ToLowerInvariant().Replace('/', '\') }
function Rules { Get-NetFirewallRule -PolicyStore ActiveStore -Direction Inbound -Enabled True }
function Said($rules) { [ordered]@{
  profiles = @(Get-NetFirewallProfile -PolicyStore ActiveStore | ForEach-Object { [ordered]@{ name = "$($_.Name)"; enabled = "$($_.Enabled)";
    default_inbound = "$($_.DefaultInboundAction)"; allow_inbound_rules = "$($_.AllowInboundRules)"; allow_local_rules = "$($_.AllowLocalFirewallRules)";
    disabled_interfaces = @($_.DisabledInterfaceAliases | ForEach-Object { "$_" }) } });
  networks = @(Get-NetConnectionProfile | ForEach-Object { [ordered]@{ alias = "$($_.InterfaceAlias)"; category = "$($_.NetworkCategory)" } });
  rules = @($rules | ForEach-Object { [ordered]@{ id = "$($_.Name)"; display = "$($_.DisplayName)"; action = "$($_.Action)"; profiles = "$($_.Profile)";
    status = "$($_.PrimaryStatus)"; source = "$($_.PolicyStoreSourceType)" } }) } }
$rules = @(Rules)
$facts = Said $rules
$app = @{}; $rules | Get-NetFirewallApplicationFilter | ForEach-Object { $app[$_.InstanceID] = $_ }
$mine = @($rules | Where-Object { $a = $app[$_.Name]; $a -ne $null -and ((Norm $a.Program) -eq 'any' -or (Norm $a.Program) -eq $want) })
$port = @{}; $addr = @{}; $svc = @{}; $ift = @{}; $ifs = @{}; $sec = @{}
if ($mine.Count) {
  $mine | Get-NetFirewallPortFilter | ForEach-Object { $port[$_.InstanceID] = $_ }
  $mine | Get-NetFirewallAddressFilter | ForEach-Object { $addr[$_.InstanceID] = $_ }
  $mine | Get-NetFirewallServiceFilter | ForEach-Object { $svc[$_.InstanceID] = $_ }
  $mine | Get-NetFirewallInterfaceTypeFilter | ForEach-Object { $ift[$_.InstanceID] = $_ }
  $mine | Get-NetFirewallInterfaceFilter | ForEach-Object { $ifs[$_.InstanceID] = $_ }
  $mine | Get-NetFirewallSecurityFilter | ForEach-Object { $sec[$_.InstanceID] = $_ }
}
$asked = @{}; $mine | ForEach-Object { $asked[$_.Name] = $true }
foreach ($r in $facts.rules) {
  $id = $r.id; $a = $app[$id]; $f = $null
  if ($asked[$id]) {
    $f = [ordered]@{}
    if ($port[$id]) { $f.protocol = "$($port[$id].Protocol)"; $f.local_ports = @($port[$id].LocalPort | ForEach-Object { "$_" }) }
    if ($addr[$id]) { $f.remote_addresses = @($addr[$id].RemoteAddress | ForEach-Object { "$_" }); $f.local_addresses = @($addr[$id].LocalAddress | ForEach-Object { "$_" }) }
    if ($svc[$id]) { $f.service = "$($svc[$id].Service)" }
    if ($ift[$id]) { $f.interface_types = "$($ift[$id].InterfaceType)" }
    if ($ifs[$id]) { $f.interfaces = @($ifs[$id].InterfaceAlias | ForEach-Object { "$_" }) }
    if ($sec[$id]) { $f.override_block = $sec[$id].OverrideBlockRules; $f.local_user = "$($sec[$id].LocalUser)"; $f.remote_user = "$($sec[$id].RemoteUser)"; $f.remote_machine = "$($sec[$id].RemoteMachine)" }
  }
  $r.program = $(if ($a) { Norm $a.Program } else { '' }); $r.package = $(if ($a) { "$($a.Package)" } else { '' }); $r.filters = $f
}
[Console]::Out.Write((ConvertTo-Json -Depth 6 -Compress @{ facts = $facts; after = (Said @(Rules)) }))
"""


def not_whole(facts, after, program):
    """WHAT KEEPS A TAKE FROM BEING ONE MOMENT'S FACTS -> words (counts and the queries' names), or None when it is whole: every profile and
    every listed rule answered, the program of each, the six filters of each rule of this program or of any; and the listing taken after the
    filters (`after`) the same as the one before them - a rule left out of a listing, or changed while the filters were read, shows there."""
    rules, prog, missing = facts["rules"], _program(program), {}

    def lacks(query, n):
        if n:
            missing[query] = n
    lacks("profiles", len(set(PROFILES) - {p["name"] for p in facts["profiles"]}))
    lacks("rules' own listing", sum(not all(_had(r.get(k)) for k in LISTED) for r in rules))
    lacks("application filters", sum(not _program(r.get("program")) for r in rules))
    ours = [_filters_of(r) for r in rules if _program(r.get("program")) in ("any", prog)]
    for query, parts in FILTERS.items():
        lacks(query + " filters", sum(not all(_had(f.get(k)) for k in parts) for f in ours))
    if missing:
        return "of %d rules, not answered: %s" % (len(rules), ", ".join("%s (%d)" % kv for kv in missing.items()))
    listing = lambda d: (sorted(map(json.dumps, d["profiles"])), sorted(map(json.dumps, d["networks"])), sorted(json.dumps([r.get(k) for k in LISTED]) for r in d["rules"]))
    was, now = listing(facts), listing(after)
    if was != now:
        return "%s listed before and after the filters differ (%d rules, then %d)" % (
            " and ".join(n for n, a, b in zip(("the profiles", "the networks", "the rules"), was, now) if a != b), len(rules), len(after["rules"]))
    return None


def _take(program, run, timeout):
    """One take: PowerShell run once -> (the facts, None) when whole, (None, the words of what kept it from being so) when not."""
    e = dict(os.environ, LET_IN_PROGRAM=_program(program))
    r = run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", _SCRIPT],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=e,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
    if r.returncode != 0:
        return None, "it ended %d: %s" % (r.returncode, " ".join((r.stderr or r.stdout or "").split())[:300])
    try:
        said = json.loads(r.stdout)
        why = not_whole(said["facts"], said["after"], program)
    except (ValueError, KeyError, TypeError) as ex:
        return None, "its answer is not the script's (%s, %d characters)" % (type(ex).__name__, len(r.stdout or ""))
    return (said["facts"], None) if why is None else (None, why)


def read(port, program, run=None, clock=time.monotonic, rest=time.sleep):
    """THE READER: the firewall's facts from the ACTIVE policy store, by a PowerShell call that changes nothing -> facts for judged(), whole
    (not_whole), or it raises. Every enabled inbound rule with its program; the filters only of those whose program is any or this one (the
    judge places the others by their program alone). THE READ'S TIME HAS ONE OWNER, HERE: a take that is not whole is kept in the flight
    record and taken again, after a rest as long as it took (so at most half of the time is reading), while another as long still ends within
    READ_TIMEOUT_S of the read's beginning; each take is given what is left of it. run, clock, rest: the rig's."""
    if os.name != "nt":
        raise OSError("this computer is not Windows: its firewall is not read")
    began, takes, why = clock(), 0, None
    while True:
        at = clock()
        try:
            facts, not_so = _take(program, run or subprocess.run, READ_TIMEOUT_S - (at - began))
        except subprocess.TimeoutExpired:
            if why is None:
                raise
            break                                              # the time is used up: what the takes before it lacked is what is known
        if facts is not None:
            return facts
        takes, why = takes + 1, not_so
        _keep({"port": port, "program": program, "take": takes, "not_whole": why})
        ended = clock()
        if ended - began + 2 * (ended - at) >= READ_TIMEOUT_S:
            break
        rest(ended - at)
    raise OSError("no whole read in %d takes, the last: %s" % (takes, why))


def record_file():
    """THE FLIGHT RECORD's file: among this instance's logs, a JSON line each."""
    return paths.STATE / "logs" / "let_in.jsonl"


def _keep(line):
    """One line into the flight record, stamped. A record that cannot be written is said on this process's own output and changes no answer."""
    try:
        fileio.append_line(record_file(), json.dumps(dict({"at": time.strftime("%Y-%m-%d %H:%M:%S")}, **line)))
    except Exception as ex:
        print("let_in: the flight record was not written (%s: %s)" % (type(ex).__name__, ex), file=sys.stderr)


def asked(port, program, read_fn=None):
    """The machine asked: whether it keeps other computers out at the port for the program -> judged()'s answer, with the read's cost in
    seconds. A read that fails is not known, said - never kept out. An answer that is not kept out is kept with what it was judged on."""
    t0, facts = time.time(), None
    try:
        facts = (read_fn or read)(port, program)
        v = judged(facts, port, program)
    except Exception as ex:
        v = {"kept_out": None, "words": "this computer's firewall could not be read (%s: %s)" % (type(ex).__name__, str(ex)[:200])}
    v["secs"] = round(time.time() - t0, 1)
    if v["kept_out"] is not True:
        _keep(dict(v, port=port, program=program, facts=facts))
    return v


# ---- the rig ----------------------------------------------------------------------------------------------------------------------
JAVA = ntpath.join("Z:\\", "Java", "jdk-17", "bin", "java.exe")      # programs the rig invents, on a drive of no machine
NODE = ntpath.join("Z:\\", "node", "node.exe")


def _prof(name, enabled="True", default="Block", rules_on="True", local="True", disabled=()):
    return {"name": name, "enabled": enabled, "default_inbound": default, "allow_inbound_rules": rules_on, "allow_local_rules": local, "disabled_interfaces": list(disabled)}


def _filters(protocol="TCP", ports=("Any",), remote=("Any",), local=("Any",), override=False, **kw):
    f = {"protocol": protocol, "local_ports": list(ports), "remote_addresses": list(remote), "local_addresses": list(local), "service": "Any",
         "interface_types": "Any", "interfaces": ["Any"], "override_block": override, "local_user": "Any", "remote_user": "Any", "remote_machine": "Any"}
    f.update(kw)
    return f


def _rule(display, action="Allow", profiles="Any", program=JAVA, status="OK", source="Local", package="", **kw):
    return {"id": display.lower().replace(" ", "-"), "display": display, "action": action, "profiles": profiles, "status": status, "source": source,
            "program": _program(program), "package": package, "filters": kw.pop("filters", _filters(**kw))}


def _selftest():
    ok = True

    def chk(nm, cond, note=""):
        nonlocal ok
        ok = ok and bool(cond)
        print(("PASS " if cond else "FAIL "), nm, note)
    paths.STATE = Path(scratch.folder(prefix="orchard-let-in-"))      # the rig's flight record, never the instance's
    kept_lines = lambda: [json.loads(ln) for ln in record_file().read_text(encoding="utf-8").splitlines()] if record_file().exists() else []
    public2 = [{"alias": "Ethernet", "category": "Public"}, {"alias": "vEthernet (Internal)", "category": "Public"}]
    three = [_prof("Domain"), _prof("Private"), _prof("Public")]
    java_allow = [_rule("Java(TM) Platform SE binary", profiles="Public", protocol="TCP"), _rule("Java(TM) Platform SE binary", profiles="Public", protocol="UDP")]
    orchard = _rule("Orchard: this computer only", action="Block", program="Any", ports=("5000", "8700", "8770"))
    J = lambda nets, profs, rules, port=5000, program=JAVA: judged({"networks": nets, "profiles": profs, "rules": rules}, port, program)
    today = J(public2, three, java_allow + [_rule("Unity Editor", action="Block", program=ntpath.join("Z:\\", "Unity", "Unity.exe"))])
    chk("TODAY'S SHAPE: an allow rule for the program on the active profile - let in, the rule named", today["kept_out"] is False and "'Java(TM) Platform SE binary' lets this program in" in today["words"], today)
    closed = J(public2, three, java_allow + [orchard])
    chk("a block rule for the port on every profile, for every remote address - kept out, the rule named (it wins over the allow rule)",
        closed["kept_out"] is True and "'Orchard: this computer only' blocks the port" in closed["words"], closed)
    mixed = [{"alias": "Ethernet", "category": "Public"}, {"alias": "Home", "category": "Private"}]
    one = J(mixed, three, [dict(orchard, profiles="Public"), _rule("Java(TM) Platform SE binary", profiles="Private")])
    chk("a block rule on one profile only while another active profile allows - let in, naming the other", one["kept_out"] is False and "Private" in one["words"] and "Java" in one["words"], one)
    off = J(public2, [_prof("Domain"), _prof("Private"), _prof("Public", enabled="False")], [orchard])
    chk("the firewall off on an active profile - let in, even with a block rule", off["kept_out"] is False and "off for this computer's Public networks" in off["words"], off)
    nic_off = J(public2, [_prof("Public", disabled=["vEthernet (Internal)"])], [orchard])
    chk("...the firewall turned off for one connected network - let in, the network named", nic_off["kept_out"] is False and "vEthernet (Internal)" in nic_off["words"], nic_off)
    default = J(public2, three, [])
    chk("the profile blocks by default and no rule lets the program in - kept out", default["kept_out"] is True and "block what no rule lets in" in default["words"], default)
    others = J(public2, three, [_rule("Node", program=NODE), _rule("Any program, port 8080", program="Any", ports=("8080", "9000-9100")),
                                _rule("Java UDP", protocol="UDP"), _rule("Java on 5001-5010", ports=("5001-5010",))])
    chk("an allow rule for another program, another port, another protocol - not counted: kept out", others["kept_out"] is True, others)
    pkg = J(public2, three, [_rule("An app's own rule", program="Any", package="S-1-15-2-1", ports=("Any",))])
    pkg_block = J(public2, three, java_allow + [dict(orchard, package="S-1-15-2-1")])
    chk("an app package's rule, allow or block, applies to that package alone - not counted: its allow lets nothing in (seen on this machine: "
        "WebViewHost's allow rule for any port), its block keeps nothing out", pkg["kept_out"] is True and pkg_block["kept_out"] is False, (pkg, pkg_block))
    named = J(public2, three, [_rule("Any program, any port", program="Any")] + java_allow)
    chk("...of two allow rules, the program's own is the one named", named["kept_out"] is False and "'Java(TM) Platform SE binary'" in named["words"], named)
    rng = J(public2, three, [_rule("Any program, 4000-6000", program="Any", ports=("4000-6000",))])
    chk("...an allow rule for any program over a range holding the port - let in", rng["kept_out"] is False and "4000-6000" in rng["words"], rng)
    some = J(public2, three, java_allow + [dict(orchard, filters=_filters(ports=("5000",), remote=("192.168.200.2/24",)))])
    chk("a block rule limited to some remote addresses does not keep everyone out - let in by the allow rule", some["kept_out"] is False and "Java" in some["words"], some)
    for nm, bent in (("a local address", dict(orchard, filters=_filters(ports=("5000",), local=("192.168.200.4",)))),
                     ("one interface type", dict(orchard, filters=_filters(ports=("5000",), interface_types="Wireless"))),
                     ("a service", dict(orchard, filters=_filters(ports=("5000",), service="w3svc"))),
                     ("another program", dict(orchard, program=_program(NODE))),
                     ("a rule not in force", dict(orchard, status="Inactive")),
                     ("a local rule where local rules are ignored", None)):
        profs = [_prof("Public", local="False")] if bent is None else three
        v = J(public2, profs, java_allow + [orchard if bent is None else bent])
        chk("...a block rule limited to %s does not keep everyone out" % nm, v["kept_out"] is False, v)
    gp = J(public2, [_prof("Public", local="False")], java_allow + [dict(orchard, source="GroupPolicy")])
    chk("...group policy's block rule counts where local rules are ignored - kept out", gp["kept_out"] is True, gp)
    over = J(public2, three, [_rule("Java past blocks", override=True), orchard])
    chk("an allow rule that overrides block rules - let in, past the block", over["kept_out"] is False and "past any block" in over["words"], over)
    shields = J(public2, [_prof("Public", rules_on="False")], java_allow)
    chk("a profile that ignores every rule and blocks by default - kept out", shields["kept_out"] is True, shields)
    open_ = J(public2, [_prof("Public", default="Allow")], [])
    chk("a profile that allows by default with no block - let in", open_["kept_out"] is False and "let in what no rule blocks" in open_["words"], open_)
    unread_filters = J(public2, three, [dict(_rule("Java(TM) Platform SE binary"), filters=None)])
    chk("UNREADABLE: an allow rule of the program whose filters were not read - not known, named", unread_filters["kept_out"] is None and "not read" in unread_filters["words"], unread_filters)
    keyword = J(public2, three, [_rule("Any program, RPC", program="Any", ports=("RPC",))])
    chk("...an allow rule whose port is a keyword the judge does not place - not known", keyword["kept_out"] is None and "RPC" in keyword["words"], keyword)
    nc = J(public2, [_prof("Public", default="NotConfigured")], [])
    chk("...a default action read as NotConfigured from the active store - not known", nc["kept_out"] is None and "NotConfigured" in nc["words"], nc)
    # A RULE IS PLACED WHEN EVERY PART THAT DECIDES IT WAS READ - block and allow alike - and an unplaced one leaves the answer that holds both ways
    bent = {"filters": lambda r: dict(r, filters=None), "program": lambda r: dict(r, program="")}
    for part, bend in bent.items():
        v = J(public2, three, java_allow + [bend(orchard)])
        chk("A BLOCK RULE WHOSE %s WAS NOT READ beside an allow rule - not known, the block named; never let in by the allow" % part.upper(),
            v["kept_out"] is None and "'Orchard: this computer only'" in v["words"] and "not read" in v["words"], v)
        v = J(public2, [_prof("Public", default="Allow")], [bend(orchard)])
        chk("...on a profile that allows by default - not known", v["kept_out"] is None and "could block" in v["words"], v)
        v = J(public2, three, [orchard, bend(_rule("Java part read"))])
        chk("...a whole block and an allow rule whose %s was not read" % part + (" - not known: whether it passes a block was not read" if part == "filters" else ", its override read as none - kept out"),
            v["kept_out"] is (None if part == "filters" else True) and (part != "filters" or "could pass it" in v["words"]), v)
        v = J(public2, three, [bend(_rule("Java part read"))])
        chk("...that allow rule alone - not known", v["kept_out"] is None, v)
        v = J(public2, three, java_allow + [orchard, bend(dict(orchard, display="Another block"))])
        chk("...a whole block beside a block not placed - kept out", v["kept_out"] is True, v)
        v = J(public2, three, [bend(orchard)])
        chk("...a block not placed where nothing lets in and the default blocks - kept out, whichever way it reads", v["kept_out"] is True, v)
    odd = dict(_rule("Of no known action"), action="")
    v1, v2, v3 = J(public2, three, [odd]), J(public2, three, java_allow + [odd]), J(public2, three, java_allow + [odd, orchard])
    chk("a rule whose action was not read is either: alone or beside an allow - not known; beside a whole block, its override read as none - kept out",
        v1["kept_out"] is None and v2["kept_out"] is None and v3["kept_out"] is True, (v1, v2, v3))
    for part in [k for keys in FILTERS.values() for k in keys if k != "override_block"] + ["local_user", "remote_user", "remote_machine"]:
        for nm, none in (("absent", None), ("empty", [""] if part in ("local_ports", "remote_addresses", "local_addresses", "interfaces") else "")):
            if none == "" and part in ("local_user", "remote_user", "remote_machine"):
                continue                                       # an empty user is no limit
            v = J(public2, three, java_allow + [dict(orchard, filters=dict(orchard["filters"], **{part: none}))])
            chk("...a block rule whose %s came %s - not known" % (part, nm), v["kept_out"] is None, v["words"])
    for nm, v in (("status", J(public2, three, java_allow + [dict(orchard, status="Unknown")])), ("source", J(public2, three, java_allow + [dict(orchard, source="")])),
                  ("profiles", J(public2, three, java_allow + [dict(orchard, profiles="")]))):
        chk("...a block rule whose %s was not read or not understood - not known" % nm, v["kept_out"] is None, v["words"])
    v = J(public2, three, [dict(_rule("Java"), filters=dict(_filters(), override_block=None)), orchard])
    chk("...an allow rule whose override was not read, beside a whole block - not known", v["kept_out"] is None and "could pass it" in v["words"], v)
    v = J(public2, three, java_allow + [dict(orchard, filters=None, program=_program(NODE)), dict(orchard, filters=None, profiles="Domain"), dict(orchard, program="", filters=_filters(ports=("8080",)))])
    chk("...a rule one part of which says another program, profile or port is left out, whatever else was not read - let in", v["kept_out"] is False, v)
    v = J(public2, three, [_rule("Java past blocks", override=True), orchard, dict(orchard, filters=None)])
    chk("...an allow rule that overrides blocks lets in, whatever is not placed", v["kept_out"] is False, v)
    v = J(public2, [dict(_prof("Public"), disabled_interfaces=None)], [orchard])
    chk("...which networks the firewall is off for not read - not known", v["kept_out"] is None, v)
    machine = [_rule("Orchard: this computer only", action="Block", program="Any", ports=("5000", "8700", "8770", "8780", "8790"))] + [
        _rule("Windows Feature Experience Pack", program="Any", protocol="Any", profiles=p_, status=s_) for p_, s_ in (("Domain, Private", "Inactive"),) * 2 + (("Any", "OK"),) * 2]
    v = J(public2, three, machine)
    chk("THE MACHINE'S OWN SHAPE (2026-12-26): the whole block rule and four allow rules for any program and port - kept out, the block named", v["kept_out"] is True and "'Orchard: this computer only' blocks" in v["words"], v)
    v = J(public2, three, [dict(machine[0], filters=None)] + machine[1:])
    chk("...its block rule only partly read - not known (a judge that left it out said: let in by 'Windows Feature Experience Pack')", v["kept_out"] is None, v)
    cases = {"facts not read": judged(None, 5000, JAVA), "rules not read": judged({"networks": public2, "profiles": three}, 5000, JAVA),
             "no network": J([], three, []), "a network of another kind": J([{"alias": "x", "category": "Unknown"}], three, []),
             "its profile not read": J(public2, [_prof("Private")], []), "no program": J(public2, three, [], program="")}
    chk("...facts not read, rules not read, no network, a network kind not understood, its profile missing, no program - each not known",
        all(v["kept_out"] is None and v["words"] for v in cases.values()), cases)
    failed = asked(5000, JAVA, read_fn=lambda p, j: (_ for _ in ()).throw(OSError("the firewall's read ended 1: Access is denied")))
    chk("a read that fails is not known, in its words, with its cost", failed["kept_out"] is None and "Access is denied" in failed["words"] and "secs" in failed, failed)
    good = asked(5000, JAVA, read_fn=lambda p, j: {"networks": public2, "profiles": three, "rules": java_allow + [orchard]})
    chk("...one that answers is judged", good["kept_out"] is True, good)
    # THE READER, on a stand-in for PowerShell and for the clock: a take is one moment's facts, whole, or it is taken again
    if os.name == "nt":
        whole = {"profiles": three, "networks": public2, "rules": java_allow + machine + [_rule("Node", program=NODE, filters=None)]}
        port_unread = {k: x for k, x in machine[0]["filters"].items() if k not in FILTERS["port"]}
        with_ = lambda r: dict(whole, rules=[r if x is machine[0] else x for x in whole["rules"]])
        without = dict(whole, rules=[x for x in whole["rules"] if x is not machine[0]])
        part = with_(dict(machine[0], filters=port_unread))
        said_ = lambda facts, after=None: (0, json.dumps({"facts": facts, "after": after or facts}))

        def taken(answers, secs=6.0):
            """read() on `answers` (the last one again and again), each taking `secs` -> (its facts or its exception, the takes' timeouts, the time it ended at, the commands)."""
            now, limits, cmds = [0.0], [], []

            def run(cmd, **kw):
                limits.append(kw["timeout"])
                cmds.append((cmd, kw["env"]["LET_IN_PROGRAM"]))
                if secs > kw["timeout"]:
                    now[0] += kw["timeout"]
                    raise subprocess.TimeoutExpired(cmd, kw["timeout"])
                now[0] += secs
                code, out = answers[min(len(limits), len(answers)) - 1]
                return subprocess.CompletedProcess(cmd, code, out if code == 0 else "", "" if code == 0 else out)
            try:
                got = read(5000, JAVA.upper(), run=run, clock=lambda: now[0], rest=lambda s: now.__setitem__(0, now[0] + s))
            except Exception as ex:
                got = ex
            return got, limits, now[0], cmds
        got, limits, ended, cmds = taken([said_(whole)])
        chk("THE READER: one PowerShell call that only reads (Get- cmdlets, the active store), the program handed in the firewall's one case, given the read's whole time; a whole take is the facts",
            cmds[0][0][0] == "powershell.exe" and "-PolicyStore ActiveStore" in cmds[0][0][-1] and not any(w in _SCRIPT for w in ("Set-NetFirewall", "New-NetFirewall", "Remove-NetFirewall", "Enable-NetFirewall", "Disable-NetFirewall", "netsh"))
            and cmds[0][1] == _program(JAVA) and got == whole and limits == [READ_TIMEOUT_S], (cmds[0][1], limits, ended))
        chk("...and nothing is kept of it", kept_lines() == [] or all("take" not in ln for ln in kept_lines()), len(kept_lines()))
        n0 = len(kept_lines())
        got, limits, ended, _c = taken([said_(part), said_(whole)])
        new = kept_lines()[n0:]
        chk("A TAKE ONLY PARTLY ANSWERED IS TAKEN AGAIN, WHOLE: the second's facts are the read's, given what is left of its time; the first is kept in the record, naming the query",
            got == whole and limits == [READ_TIMEOUT_S, READ_TIMEOUT_S - 12] and len(new) == 1 and "port filters (1)" in new[0]["not_whole"], (limits, ended, new))
        for nm, bad, words in (("a rule with no program", said_(with_(dict(machine[0], program="", filters=None))), "application filters (1)"),
                               ("a rule with no filter at all", said_(with_(dict(machine[0], filters={}))), "security filters (1)"),
                               ("a rule whose listing is half empty", said_(with_(dict(machine[0], action=""))), "rules' own listing (1)"),
                               ("a profile missing", said_(dict(whole, profiles=three[:2])), "profiles (1)"),
                               ("a rule left out of the first listing", said_(without, whole), "the rules listed before and after"),
                               ("a rule left out of the second", said_(whole, without), "the rules listed before and after"),
                               ("a call that failed", (1, "Access is denied"), "Access is denied"), ("an answer cut short", (0, '{"facts": {"prof'), "not the script's")):
            n0 = len(kept_lines())
            got, limits, ended, _c = taken([bad, said_(whole)])
            new = kept_lines()[n0:]
            chk("...%s - the same" % nm, got == whole and len(limits) == 2 and len(new) == 1 and words in new[0]["not_whole"], [ln["not_whole"] for ln in new])
            got, limits, ended, _c = taken([bad])
            chk("...and one that stays so raises within the read's time, naming what was missing - never its facts", isinstance(got, OSError) and words in str(got) and len(limits) > 1 and ended <= READ_TIMEOUT_S, (str(got), len(limits), ended))
        got, limits, ended, _c = taken([said_(part)], secs=40.0)
        chk("...a take that could not end within the time is not begun", isinstance(got, OSError) and len(limits) == 1 and ended == 40.0, (str(got), limits, ended))
        got, limits, ended, _c = taken([said_(whole)], secs=1000.0)
        hung = asked(5000, JAVA, read_fn=lambda p, j: (_ for _ in ()).throw(got))
        chk("A READ BEGUN ENDS IN AN ANSWER WITHIN ITS BOUND: its PowerShell is given a timeout under ENDS_WITHIN_S, and one that does not end in it "
            "is not known, said", limits == [READ_TIMEOUT_S] and ended == READ_TIMEOUT_S < ENDS_WITHIN_S and hung["kept_out"] is None and "TimeoutExpired" in hung["words"], (limits, ended, hung))
    # THE FLIGHT RECORD: what an answer that is not kept out was judged on
    let_, kept_ = {"networks": public2, "profiles": three, "rules": java_allow}, {"networks": public2, "profiles": three, "rules": machine}
    n0 = len(kept_lines())
    a = [asked(5000, JAVA, read_fn=lambda p, j, f_=f_: f_) for f_ in (kept_, let_, dict(kept_, rules=[dict(machine[0], filters=None)] + machine[1:]))]
    a.append(asked(5000, JAVA, read_fn=lambda p, j: (_ for _ in ()).throw(OSError("no answer"))))
    new = kept_lines()[n0:]
    chk("THE FLIGHT RECORD: let in, not known and a failed read are a line each, kept out none - and a line's facts judged again give its answer",
        [x["kept_out"] for x in a] == [True, False, None, None] and [ln["kept_out"] for ln in new] == [False, None, None] and "no answer" in new[2]["words"] and new[2]["facts"] is None
        and all(judged(ln["facts"], ln["port"], ln["program"]) == {"kept_out": ln["kept_out"], "words": ln["words"]} for ln in new[:2]), [(ln["at"], ln["kept_out"], ln["words"][:60]) for ln in new])
    big = dict(let_, rules=java_allow * 2000)
    for _k in range(12):
        asked(5000, JAVA, read_fn=lambda p, j: big)
    sizes = {f.name: f.stat().st_size for f in record_file().parent.iterdir()}
    line = len(json.dumps(big))
    chk("...bounded: two files, each at most the rolling log's size and one line", set(sizes) == {"let_in.jsonl", "let_in.jsonl.1"} and max(sizes.values()) <= fileio.ROLL_AT + 2 * line and 12 * line > 2 * fileio.ROLL_AT, (sizes, line))
    blocked = Path(scratch.folder(prefix="orchard-let-in-")) / "state"
    blocked.write_text("a file where the state's folder would be", encoding="utf-8")
    paths.STATE = blocked
    v = asked(5000, JAVA, read_fn=lambda p, j: let_)
    chk("...a record that cannot be written changes no answer", v["kept_out"] is False and "Java" in v["words"], v)
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
