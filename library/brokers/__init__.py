"""The execution stage of the Books foundation: one interface (base.Broker), one adapter per mode - sim (the model's own fills
from the next bar), ibkr-paper and ibkr-live (real orders, real fills). The trader cannot tell them apart; the ledger has the
same columns for all three, so model fills and broker fills sit side by side.

WHAT A PERSON GIVES THE BROKER IS A SETTING (2026-12-18), read as every setting is (library/settings.py: the process's environment, else
the checkout's .env), never a file of its own:
  PAPER_LOGIN   the paper account's username and password, given together or not at all: given, the supervisor runs the gateway's
                session owner (app/gateway.py --own), which logs in with them; nothing else reads them
  LIVE_KEYS     the live account's Self-Service OAuth consumer key and tokens, given together or not at all (and IBKR_LIVE_REALM, with
                its default): the OAuth client is signed with them and the key files in the instance's broker folder (paths.IBKR)
What is no person's to give stays the code's: the gateway's port (GATEWAY_PORT, IBKR's own default in the gateway's conf.yaml), the key
files' names (KEY_FILES) and their folder, the instance's own (paths.IBKR) - so an instance with a state of its own (a verify instance,
the dev server, a rig) finds no key files and no session fact, whatever its environment holds, and can never open a session.
WHAT EACH THING A PERSON PICKS NEEDS (THINGS: the Portfolio pane, a book in the mode ibkr-paper, one in ibkr-live) is asked here once
(needs), and offered() says it for every thing in one shape - the server hands it to the page, which greys what is not given with
these words, and every route that does a thing refuses by the same needs."""
import paths
import settings

PAPER_LOGIN = ("IBKR_PAPER_USERNAME", "IBKR_PAPER_PASSWORD")
LIVE_KEYS = ("IBKR_LIVE_CONSUMER_KEY", "IBKR_LIVE_ACCESS_TOKEN", "IBKR_LIVE_ACCESS_TOKEN_SECRET")
KEY_FILES = ("dh_prime.txt", "private_encryption.pem", "private_signature.pem")
GATEWAY_PORT = 5000


def paper_login(root=None, needed=False):
    """The paper account's login: {setting: value} of PAPER_LOGIN, None when none is given (no gateway on this machine) unless `needed`;
    settings.Missing when only part is given, or none and `needed` - names alone, never a value."""
    return settings.together(PAPER_LOGIN, "the paper account's login", root, needed)


def live_keys(root=None, needed=False):
    """The live account's keys: {setting: value} of LIVE_KEYS and IBKR_LIVE_REALM, None when none is given unless `needed`;
    settings.Missing when only part is given, or none and `needed`, or when they are given and a key file is not in the instance's
    broker folder (paths.IBKR) - names alone, never a value."""
    got = settings.together(LIVE_KEYS, "the live account's keys", root, needed)
    if got is None:
        return None
    gone = [f for f in KEY_FILES if not (paths.IBKR / f).exists()]
    if gone:
        raise settings.Missing("the live account's keys: given, but %s %s not in %s, this instance's broker folder" % (
            ", ".join(gone), "is" if len(gone) == 1 else "are", paths.IBKR))
    return dict(got, IBKR_LIVE_REALM=settings.get("IBKR_LIVE_REALM", root))


THINGS = {                     # WHAT A PERSON CAN PICK THAT A BROKER STANDS BEHIND, and the reader of what each needs (2026-12-19): every mode a book trades in, and the Portfolio pane
    "sim": lambda root, needed: {},   # a book in the mode sim: the model's own fills, nothing to give
    "portfolio": live_keys,    # the Portfolio pane: the live account read
    "ibkr-paper": paper_login,  # a book in the mode ibkr-paper: the paper account traded through the gateway the login runs
    "ibkr-live": live_keys,    # a book in the mode ibkr-live: the live account traded
}


def needs(thing, root=None):
    """WHAT `thing` (one of THINGS) NEEDS, GIVEN ON THIS MACHINE: its reader's values; settings.Missing naming exactly what is not given (the
    settings by name, a key file by name, where each goes) - the one answer the page's offer and every route that does the thing ask."""
    return THINGS[thing](root, needed=True)


def offered(root=None):
    """EVERY THING OF THINGS AS THE PAGE OFFERS IT: {thing: None when what it needs is given, else the reason in words} - from needs, so an
    offer and a route's refusal are one answer. A settings file that cannot be read (settings.Bad) is the reason too: it waits on a person."""
    out = {}
    for thing in THINGS:
        try:
            needs(thing, root)
            out[thing] = None
        except (settings.Missing, settings.Bad) as e:
            out[thing] = "needs %s (%s says what each setting is and where it comes from)" % (e, settings.PAGE.relative_to(settings.ROOT).as_posix())
    return out


def gateway_here(root=None):
    """WHETHER THIS MACHINE RUNS THE GATEWAY, one rule (the supervisor's child, the server's quote): the paper account's login is given, wholly
    or in part - in part, the session owner runs and its login says what is missing, in its log and in the session fact every page reads."""
    try:
        return paper_login(root) is not None
    except settings.Missing:
        return True
