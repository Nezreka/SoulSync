"""Processync: paired helper machines that take analysis jobs off this
server (design-worker.md). A worker is an extra CPU/GPU on the home
network: it pairs with its own Ed25519 key, pulls jobs the server offers,
streams the bytes it needs, and hands results back. It holds nothing of
the library and writes nothing itself; the server stays the only brain
and the only writer.

store.py owns the rows (workers, their pairing claims, the jobs they
hold), auth.py checks the signatures on every request, service.py is the
job exchange itself: what is offered, what a result must look like, and
how a finished job lands through the local analysis worker's own save
path.
"""
