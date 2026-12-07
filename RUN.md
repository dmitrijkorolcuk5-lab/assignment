# How to run

Python 3.11 or newer, standard library only. Run from the folder that holds `solution/`, `starter/`
and `tests/`.

Run the tests against the solution (all 46 must pass):

    IMPL=solution python3 -m unittest discover -s tests

Run them against the starter (every test must fail):

    IMPL=starter python3 -m unittest discover -s tests

On Windows PowerShell:

    $env:IMPL="solution"; python -m unittest discover -s tests
    $env:IMPL="starter";  python -m unittest discover -s tests

To check for warnings, add `-W error` after `python3`.
