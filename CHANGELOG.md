# agent-governor v1.2.0

Validate a coding task from the initial brief to the final merge decision using six offline checks. Verify a saved evidence bundle without a model account.

## Install from a release

Python 3.11 or later. The wheel has no third-party runtime dependencies.

Download `agent_governor-1.2.0-py3-none-any.whl` and `SHA256SUMS` from the [release page](https://github.com/yuezhihuafou/agent-governor/releases/tag/v1.2.0). In the download directory, verify the file with `sha256sum --check --ignore-missing SHA256SUMS` on Linux. Install it in a dedicated environment.

```sh
python3 -m pip install --no-deps ./agent_governor-1.2.0-py3-none-any.whl
```

## Reproduce the example

The tagged source includes the example inputs and tests. Run these commands from a new directory.

```sh
git clone --depth 1 --branch v1.2.0 https://github.com/yuezhihuafou/agent-governor.git
cd agent-governor
python3 -m agent_governor verify results/pool/repair
python3 -m unittest discover -s tests
```

See the [README](https://github.com/yuezhihuafou/agent-governor/blob/v1.2.0/README.md) for assumptions and limitations. Released under the [MIT license](https://github.com/yuezhihuafou/agent-governor/blob/v1.2.0/LICENSE).
