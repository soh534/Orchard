# Orchard's settings

Orchard reads its settings from a file named `.env` in its folder: one `NAME=value` per line, and a line starting with `#` is a note. A setting given in the environment of the process comes before the file. To begin, copy `.env.example` to `.env` and fill in its lines.

*Written from `library/settings.py`: a setting is changed there, and this page is written again from it.*

## Asked: only you can know these

`.env.example` holds these. None has a default: without one, the work that needs it stops and says so.

### POLYGON_API_KEY: the key to the price vendor, Polygon.io

The key Orchard asks Polygon.io for prices with. Make one in your account at https://polygon.io/ (under API keys).

- Without it, Orchard holds no prices, and its page says so.
- Default: none possible
- Example: `POLYGON_API_KEY=the-key-from-your-polygon-account`

### SEC_CONTACT: who asks the SEC for the companies' filings

A name and an e-mail address. The SEC requires every program that reads its EDGAR filings to say who is asking.

- Without it, the companies' filings (their fundamentals) are not read; the prices and everything made of them are.
- Default: none possible
- Example: `SEC_CONTACT=Jane Doe jane@example.com`

## Optional: each is already right without an answer

To choose something else, add the setting's line to the same `.env`.

### ORCHARD_HOST: the address Orchard's pages answer on

The network address the app and the supervisor's status page answer on. 127.0.0.1 is this computer only. 0.0.0.0 is every network this computer is on, so a phone or another computer there can open Orchard. Orchard has no sign-in: opening it this way opens the app to everyone on those networks.

- Without it, only this computer can open Orchard.
- Default: `127.0.0.1`
- Example: `ORCHARD_HOST=0.0.0.0`

### ORCHARD_UPDATES_FROM: the git remote Orchard updates itself from

The name of a git remote of this checkout, like origin. Every minute Orchard fetches it, tests the work pushed to its candidate branch and to branches named queue/..., pushes what passes to its main branch and runs it here, and tests the whole once a night. It pushes, so it must be a repository you may write to.

- Without it, Orchard runs this checkout's code as it stands: it changes only when you change it.
- Default: none
- Example: `ORCHARD_UPDATES_FROM=origin`

### ORCHARD_RECORDING_HOURS: how many hours of use Orchard keeps a recording of

A number of hours, like 4 or 1.5. Orchard keeps what each open page showed, a frame at a time, and a video of the browser window showing Orchard on this computer, so that a fault can be found after it happened; anything older is removed.

- Without it, nothing is recorded, and no recorder runs.
- Default: `0`
- Example: `ORCHARD_RECORDING_HOURS=4`
