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

### APP_ADDRESS: the address Orchard's pages answer on

The network address the app and the supervisor's status page listen on. 127.0.0.1 is reached only as 127.0.0.1 or localhost. 0.0.0.0 is every network this computer is on, so this computer can also open Orchard by its own name or network address. Whatever the address, these pages answer only this computer's own requests; another device signs in at SIGN_IN_PORT.

- Without it, Orchard is opened at 127.0.0.1 or localhost alone.
- Default: `127.0.0.1`
- Example: `APP_ADDRESS=0.0.0.0`

### SIGN_IN_PORT: the port another device signs in at

The port another device of yours opens Orchard at, over https, after signing in. It is closed until you set a password on this computer.

- Without it, it is 8443, closed until a password is set.
- Default: `8443`
- Example: `SIGN_IN_PORT=8443`

### SIGN_IN_DAYS: how long a device stays signed in

How many days a sign-in lasts on a device.

- Without it, a device signs in again after 30 days.
- Default: `30`
- Example: `SIGN_IN_DAYS=30`

### UPDATES_FROM: the git remote Orchard updates itself from

The name of a git remote of this checkout, like origin. Every minute Orchard fetches it, tests the work pushed to its candidate branch and to branches named queue/..., pushes what passes to its main branch and runs it here, and tests the whole once a night. It pushes, so it must be a repository you may write to.

- Without it, Orchard runs this checkout's code as it stands: it changes only when you change it.
- Default: none
- Example: `UPDATES_FROM=origin`

### RECORDING_HOURS: how many hours of use Orchard keeps a recording of

A number of hours, like 4 or 1.5. Orchard keeps what each open page showed, a frame at a time, and a video of the browser window showing Orchard on this computer, so that a fault can be found after it happened; anything older is removed.

- Without it, nothing is recorded, and no recorder runs.
- Default: `0`
- Example: `RECORDING_HOURS=4`

### IBKR_PAPER_USERNAME: the username of your IBKR paper account

The username you log in to your Interactive Brokers paper trading account with (IBKR's Client Portal, under Settings, Paper Trading Account). Given with IBKR_PAPER_PASSWORD, it is the paper account's login: the supervisor runs IBKR's Client Portal Gateway on this computer and logs in to the paper account with it, and the books in the mode ibkr-paper place their orders there. The paper account trades no real money.

- Without it, the supervisor runs no gateway; the mode ibkr-paper is greyed where a book is made, saying what is not given, a book already in it says so in the Books pane, and the sim books run.
- Default: none
- Example: `IBKR_PAPER_USERNAME=your-paper-username`

### IBKR_PAPER_PASSWORD: the password of your IBKR paper account

The password of the paper account whose username is IBKR_PAPER_USERNAME. The two are given together or not at all.

- Without it, the supervisor runs no gateway; the mode ibkr-paper is greyed where a book is made, saying what is not given, a book already in it says so in the Books pane, and the sim books run.
- Default: none
- Example: `IBKR_PAPER_PASSWORD=your-paper-password`

### IBKR_LIVE_CONSUMER_KEY: the consumer key of your live IBKR account's OAuth keys

Your live Interactive Brokers account's Self-Service OAuth keys are three settings, given together or not at all: this consumer key, IBKR_LIVE_ACCESS_TOKEN and IBKR_LIVE_ACCESS_TOKEN_SECRET, made on IBKR's Self-Service OAuth page for one of your account's users, with their key files (dh_prime.txt, private_encryption.pem, private_signature.pem) in .local\ibkr. With them the Portfolio pane reads the live account, and a book in the mode ibkr-live places real orders with real money in it. Nothing in Orchard makes these keys read-only: whether they can trade is decided at IBKR, by the user they are made for.

- Without it, the Portfolio pane's button is greyed, saying which settings are not given, and a book in the mode ibkr-live cannot trade: the Books pane says the same.
- Default: none
- Example: `IBKR_LIVE_CONSUMER_KEY=the-consumer-key-from-ibkr`

### IBKR_LIVE_ACCESS_TOKEN: the access token of your live IBKR account's OAuth keys

The access token IBKR's Self-Service OAuth page gave for IBKR_LIVE_CONSUMER_KEY.

- Without it, the Portfolio pane's button is greyed, saying which settings are not given, and a book in the mode ibkr-live cannot trade: the Books pane says the same.
- Default: none
- Example: `IBKR_LIVE_ACCESS_TOKEN=the-access-token-from-ibkr`

### IBKR_LIVE_ACCESS_TOKEN_SECRET: the access token secret of your live IBKR account's OAuth keys

The access token secret IBKR's Self-Service OAuth page gave with IBKR_LIVE_ACCESS_TOKEN.

- Without it, the Portfolio pane's button is greyed, saying which settings are not given, and a book in the mode ibkr-live cannot trade: the Books pane says the same.
- Default: none
- Example: `IBKR_LIVE_ACCESS_TOKEN_SECRET=the-access-token-secret-from-ibkr`

### IBKR_LIVE_REALM: the realm of your live IBKR account's OAuth keys

The realm IBKR's Self-Service OAuth page names for IBKR_LIVE_CONSUMER_KEY. A consumer key made on that page for your own account has the realm limited_poa.

- Without it, the realm is limited_poa.
- Default: `limited_poa`
- Example: `IBKR_LIVE_REALM=limited_poa`
