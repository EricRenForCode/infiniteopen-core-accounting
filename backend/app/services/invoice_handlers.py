"""Trusted application handlers, registered in code and loaded lazily by workers.

Each async handler(factory, batch_id, item_id, payload) owns its transactions.
Handlers must recheck item versions/status under the batch lock and be safe to
replay after a worker loss. Broker messages never select arbitrary functions.
"""

HANDLERS: dict = {}
FAILURE_HANDLERS: dict = {}
