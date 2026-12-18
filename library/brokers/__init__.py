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
the dev server, a rig) finds no key files and no session fact, whatever its environment holds, and can never open a session."""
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


def gateway_here(root=None):
    """WHETHER THIS MACHINE RUNS THE GATEWAY, one rule (the supervisor's child, the server's quote): the paper account's login is given, wholly
    or in part - in part, the session owner runs and its login says what is missing, in its log and in the session fact every page reads."""
    try:
        return paper_login(root) is not None
    except settings.Missing:
        return True
