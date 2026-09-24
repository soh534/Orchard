"""The execution stage of the Books foundation: one interface (base.Broker), one adapter per mode - sim (the model's own fills
from the next bar), ibkr-paper and ibkr-live (real orders, real fills). The trader cannot tell them apart; the ledger has the
same columns for all three, so model fills and broker fills sit side by side."""
