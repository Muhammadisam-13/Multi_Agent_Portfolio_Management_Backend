"""Faithfulness layer (Prompt 7, D36): checks around the plain debate, a retry with feedback, then lower confidence or abstain (docs/faithfulness.md).

    grounding.py   L0 deterministic grounding of every claim and of the judge's numbers; L1 one batched model call on claim support
    alignment.py   L0 cross-agent alignment: verdict coverage and consistency
    decision.py    L0 decision-consistency rules; L2 consistency reruns of the judge
    flip.py        L2 counterfactual flip test with a control
    policy.py      the retry / lower-confidence / abstain policy
    pipeline.py    run the plain debate plus the layer, or apply the layer to a stored run
    selftest.py    fault injection: what L0 detects and what it does not
    label_check.py the hand-labelled claim sample against the L1 check (one real model call)
"""
