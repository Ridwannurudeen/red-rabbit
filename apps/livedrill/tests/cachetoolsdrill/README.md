# cachetoolsdrill tests

The tests of the cachetools drill. Run one pytest process for each file:

```sh
RR_CACHETOOLS_CLONE=<local clone of cachetools> PYTHONPATH=skeleton:apps/guarddrill:apps/line \
    python -m pytest -q -p no:cacheprovider apps/livedrill/tests/cachetoolsdrill/test_parity.py
```

`RR_CACHETOOLS_CLONE` names a local git clone that holds the pin; the fixture builds a Context_Dir from
it in a temporary folder. `RR_CTDRILL_CONTEXT` names a Context_Dir built already. With neither, the
tests that need the upstream files skip. The worker runs in a plain child process; no test needs
Docker except `test_acceptance_docker.py`, which skips without it (and without the image `rr-ctdrill:1`).