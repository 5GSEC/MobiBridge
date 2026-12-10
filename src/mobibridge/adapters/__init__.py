"""Adapters: one implementation of a capability per environment.

- sim:   bundled sample data; no cluster or RAN needed (tests, demos, evaluation)
- osc:   O-RAN SC near-RT RIC (SDL via Redis, xApps via Kubernetes/Helm)  [planned]
- oai:   OpenAirInterface gNB-CU driven through its config file
- ocudu: OCUDU CU/DU                                                       [planned]
- mitre: MITRE FiGHT threat knowledge
"""
