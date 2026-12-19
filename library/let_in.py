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
      None    not known: anything not read or not understood (a failed call, a value the judge does not model, a rule whose scope it cannot
              place) - the reason in words. Never "kept out" by default.
  read(port, program) -> the facts, read from the ACTIVE policy store (the sum of every store: group policy's rules count)
  asked(port, program) -> judged(read(...)) with what the read cost ("secs"); a read that fails is not known, never kept out; a read
      begun ends in an answer within ENDS_WITHIN_S (its PowerShell is ended at READ_TIMEOUT_S)

What the values mean is Microsoft's own (Set-NetFirewallProfile, learn.microsoft.com/powershell/module/netsecurity/set-netfirewallprofile):
DefaultInboundAction Block "blocks inbound network traffic that does not match an inbound rule", Allow "allows all inbound network traffic,
whether or not it matches an inbound rule"; NotConfigured is "valid only when configuring a Group Policy Object" - the computer's default is
Block, and the active store says the value in force (read on this machine: the local store says NotConfigured, the active store Block), so a
NotConfigured read from the active store is not understood. AllowInboundRules False: "all inbound firewall rules are ignored"; AllowLocalFirewall
Rules False: "the firewall rules defined by the local administrator are ignored". DisabledInterfaceAliases: "interfaces on which firewall
settings are excluded". A block rule wins over an allow rule unless the allow rule overrides block rules (its security filter).
A rule of an app package (its Package) applies to that package's processes alone; the listener is a program of no package, so such a rule is
neither side (seen on this machine: WebViewHost's allow rule for any program, any port).

  python library/let_in.py              the rig: the judge on facts written by hand
"""
import json
import ntpath
import os
import subprocess
import sys
import time

import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

PROFILES = ("Domain", "Private", "Public")
CATEGORY = {"Public": "Public", "Private": "Private", "DomainAuthenticated": "Domain"}   # a connected network's category -> the profile that judges it
READ_TIMEOUT_S = 90                                  # the read's PowerShell is ended after this (subprocess.run's timeout: TimeoutExpired, not known)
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


def _is_any(v):
    vs = _anys(v)
    return vs is not None and len(vs) == 1 and vs[0].lower() == "any"


def _profiles(text):
    """The profiles a rule names -> a set, or None when the words are not the firewall's."""
    t = str(text or "").strip()
    if t.lower() == "any":
        return set(PROFILES)
    got = {w.strip() for w in t.split(",") if w.strip()}
    return got if got and got <= set(PROFILES) else None


def _covers_port(ports, port):
    """True (the port is among them), False (it is not), None (a keyword the judge does not place)."""
    vs = _anys(ports)
    if vs is None:
        return None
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
    return str(protocol or "").strip().lower() in ("any", "tcp", "6")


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
    off_on = sorted(set(_anys(prof.get("disabled_interfaces")) or []) & set(aliases))
    if off_on:
        return False, "the firewall is turned off for the network %s" % ", ".join(off_on)
    local = str(prof.get("allow_local_rules"))
    blocks, allows, overrides, unknown = [], [], [], []
    for r in rules:
        action = str(r.get("action"))
        ps = _profiles(r.get("profiles"))
        if ps is None:
            if action == "Allow":
                unknown.append("%s (its profiles read %r)" % (_named(r), r.get("profiles")))
            continue
        if P not in ps:
            continue
        prog = _program(r.get("program"))
        if prog not in ("any", program):
            continue                                       # another program's rule: neither side
        if r.get("package"):
            continue                                       # an app package's rule applies to that package's processes alone, and the listener is a program of no package: neither side
        f = r.get("filters")
        if not isinstance(f, dict):
            if action == "Allow":
                unknown.append("%s (its filters were not read)" % _named(r))
            continue
        if not _covers_tcp(f.get("protocol")):
            continue
        port_in = _covers_port(f.get("local_ports"), port)
        if port_in is False:
            continue
        if action == "Block":
            whole = (port_in is True and str(r.get("status")) == "OK" and (str(r.get("source")) != "Local" or local == "True")
                     and _is_any(f.get("remote_addresses")) and _is_any(f.get("local_addresses"))
                     and _is_any(f.get("interface_types")) and _is_any(f.get("interfaces")) and _is_any(f.get("service"))
                     and all(_is_any(f.get(k)) or not f.get(k) for k in ("local_user", "remote_user", "remote_machine")))
            if whole:
                blocks.append(r)
            continue
        if action != "Allow":
            unknown.append("%s (its action reads %r)" % (_named(r), action))
            continue
        if port_in is None:
            unknown.append("%s (its ports read %s)" % (_named(r), ", ".join(_anys(f.get("local_ports")) or [])))
            continue
        allows.append(r)                                   # whatever narrower scope it has: it may let some computer in
        if f.get("override_block") is not False:
            overrides.append(r)                            # it passes a block (or whether it does was not read)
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
        return True, "on %s networks the rule %s blocks the port" % (P, _named(blocks[0]))
    if default == "Allow":
        return False, "%s networks let in what no rule blocks, and no rule blocks the port for everyone" % P
    if allows:
        allows.sort(key=lambda r: _program(r.get("program")) != program)   # the rule of this very program named first
        return False, "on %s networks the rule %s lets this program in" % (P, _named(allows[0]))
    if unknown:
        return None, "on %s networks no rule blocks the port, and these could not be placed: %s" % (P, "; ".join(unknown[:3]))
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


# ---- the read: one PowerShell call, read-only, JSON out ---------------------------------------------------------------------------
_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$want = [Environment]::GetEnvironmentVariable('LET_IN_PROGRAM')
function Norm($p) { if ("$p" -eq 'Any') { return 'any' } return ([Environment]::ExpandEnvironmentVariables("$p")).ToLowerInvariant().Replace('/', '\') }
$profiles = @(Get-NetFirewallProfile -PolicyStore ActiveStore | ForEach-Object { [ordered]@{ name = "$($_.Name)"; enabled = "$($_.Enabled)";
  default_inbound = "$($_.DefaultInboundAction)"; allow_inbound_rules = "$($_.AllowInboundRules)"; allow_local_rules = "$($_.AllowLocalFirewallRules)";
  disabled_interfaces = @($_.DisabledInterfaceAliases | ForEach-Object { "$_" }) } })
$networks = @(Get-NetConnectionProfile | ForEach-Object { [ordered]@{ alias = "$($_.InterfaceAlias)"; category = "$($_.NetworkCategory)" } })
$rules = @(Get-NetFirewallRule -PolicyStore ActiveStore -Direction Inbound -Enabled True)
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
$out = @($rules | ForEach-Object {
  $id = $_.Name; $a = $app[$id]; $f = $null
  if ($port[$id] -and $addr[$id] -and $svc[$id] -and $ift[$id] -and $ifs[$id] -and $sec[$id]) {
    $f = [ordered]@{ protocol = "$($port[$id].Protocol)"; local_ports = @($port[$id].LocalPort | ForEach-Object { "$_" });
      remote_addresses = @($addr[$id].RemoteAddress | ForEach-Object { "$_" }); local_addresses = @($addr[$id].LocalAddress | ForEach-Object { "$_" });
      service = "$($svc[$id].Service)"; interface_types = "$($ift[$id].InterfaceType)"; interfaces = @($ifs[$id].InterfaceAlias | ForEach-Object { "$_" });
      override_block = [bool]$sec[$id].OverrideBlockRules; local_user = "$($sec[$id].LocalUser)"; remote_user = "$($sec[$id].RemoteUser)"; remote_machine = "$($sec[$id].RemoteMachine)" }
  }
  [ordered]@{ id = "$id"; display = "$($_.DisplayName)"; action = "$($_.Action)"; profiles = "$($_.Profile)"; status = "$($_.PrimaryStatus)";
    source = "$($_.PolicyStoreSourceType)"; program = $(if ($a) { Norm $a.Program } else { '' }); package = $(if ($a) { "$($a.Package)" } else { '' }); filters = $f }
})
[Console]::Out.Write((ConvertTo-Json -Depth 6 -Compress @{ profiles = $profiles; networks = $networks; rules = $out }))
"""


def read(port, program, run=None):
    """THE READER: the firewall's facts from the ACTIVE policy store, in one PowerShell call that changes nothing -> facts for judged().
    Every enabled inbound rule with its program; the filters only of those whose program is any or this one (the judge places the others
    by their program alone, and a rule of this program with no filters read is not known). Raises when the call fails. run: the rig's."""
    if os.name != "nt":
        raise OSError("this computer is not Windows: its firewall is not read")
    e = dict(os.environ, LET_IN_PROGRAM=_program(program))
    r = (run or subprocess.run)(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", _SCRIPT],
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=READ_TIMEOUT_S, env=e,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
    if r.returncode != 0:
        raise OSError("the firewall's read ended %d: %s" % (r.returncode, " ".join((r.stderr or r.stdout or "").split())[:300]))
    return json.loads(r.stdout)


def asked(port, program, read_fn=None):
    """The machine asked: whether it keeps other computers out at the port for the program -> judged()'s answer, with the read's cost in
    seconds. A read that fails is not known, said - never kept out."""
    t0 = time.time()
    try:
        facts = (read_fn or read)(port, program)
    except Exception as ex:
        return {"kept_out": None, "words": "this computer's firewall could not be read (%s: %s)" % (type(ex).__name__, str(ex)[:200]), "secs": round(time.time() - t0, 1)}
    return dict(judged(facts, port, program), secs=round(time.time() - t0, 1))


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
    public2 = [{"alias": "Ethernet", "category": "Public"}, {"alias": "vEthernet (Internal)", "category": "Public"}]
    three = [_prof("Domain"), _prof("Private"), _prof("Public")]
    java_allow = [_rule("Java(TM) Platform SE binary", profiles="Public", protocol="TCP"), _rule("Java(TM) Platform SE binary", profiles="Public", protocol="UDP")]
    orchard = _rule("Orchard: this computer only", action="Block", program="Any", ports=("5000", "8700", "8770", "8780", "8790"))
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
    cases = {"facts not read": judged(None, 5000, JAVA), "rules not read": judged({"networks": public2, "profiles": three}, 5000, JAVA),
             "no network": J([], three, []), "a network of another kind": J([{"alias": "x", "category": "Unknown"}], three, []),
             "its profile not read": J(public2, [_prof("Private")], []), "no program": J(public2, three, [], program="")}
    chk("...facts not read, rules not read, no network, a network kind not understood, its profile missing, no program - each not known",
        all(v["kept_out"] is None and v["words"] for v in cases.values()), cases)
    failed = asked(5000, JAVA, read_fn=lambda p, j: (_ for _ in ()).throw(OSError("the firewall's read ended 1: Access is denied")))
    chk("a read that fails is not known, in its words, with its cost", failed["kept_out"] is None and "Access is denied" in failed["words"] and "secs" in failed, failed)
    good = asked(5000, JAVA, read_fn=lambda p, j: {"networks": public2, "profiles": three, "rules": java_allow + [orchard]})
    chk("...one that answers is judged", good["kept_out"] is True, good)
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(cmd=cmd, program=kw["env"]["LET_IN_PROGRAM"], timeout=kw.get("timeout"))
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"profiles": three, "networks": public2, "rules": java_allow}), "")
    if os.name == "nt":
        got = judged(read(5000, JAVA.upper(), run=fake_run), 5000, JAVA)
        chk("THE READER: one PowerShell call that only reads (Get- cmdlets, the active store), the program handed in the firewall's one case",
            seen["cmd"][0] == "powershell.exe" and "-PolicyStore ActiveStore" in seen["cmd"][-1] and not any(w in _SCRIPT for w in ("Set-NetFirewall", "New-NetFirewall", "Remove-NetFirewall", "Enable-NetFirewall", "Disable-NetFirewall", "netsh"))
            and seen["program"] == _program(JAVA) and got["kept_out"] is False, (seen.get("program"), got))

        def hung_run(cmd, **kw):
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
        hung = asked(5000, JAVA, read_fn=lambda p, j: read(p, j, run=hung_run))
        chk("A READ BEGUN ENDS IN AN ANSWER WITHIN ITS BOUND: its PowerShell is given a timeout under ENDS_WITHIN_S, and one that does not end in it "
            "is not known, said", seen["timeout"] == READ_TIMEOUT_S and READ_TIMEOUT_S < ENDS_WITHIN_S and hung["kept_out"] is None and "TimeoutExpired" in hung["words"], (seen.get("timeout"), hung))
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
