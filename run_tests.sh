#!/usr/bin/env bash
# Uruchamia oba zestawy testów osobno (patrz pytest.ini).
set -u
rc=0
python -m pytest tests test_position_sizing.py -q || rc=1
python -m pytest ml/tests -q || rc=1
exit $rc
