# Balanced model preflight

`validate_balanced_preflight.py` is a deliberately small, standard-library-only
gate before committing to a new Balanced-model export. It is not a model runner,
does not download a weight, and cannot make a candidate release-runnable.

The policy has nine ordered gates. The first unresolved gate must be recorded as
`blocked`; every later gate must be `not-run`. This prevents an attractive sample
image, an old ONNX graph, or a partial benchmark from bypassing legal review,
immutable identity, the 3 GiB budget, the private regression, or all 20
exact-procedural strength-50 guardrails.

Run the recorded decision:

```bash
python3 tools/model-preflight/validate_balanced_preflight.py \
  models/preflight/balanced-v1/ben2-base.json
```

Ask whether export work is permitted (this must currently fail for BEN2):

```bash
python3 tools/model-preflight/validate_balanced_preflight.py \
  models/preflight/balanced-v1/ben2-base.json \
  --require-export-eligible
```

Future approval work must first provide immutable, content-addressed written review
evidence for both legal gates. A preflight pass permits full parity work only; it
never adds a model to `models/manifest.json`, downloads a model, or changes the
desktop engine list.
