# Run the paper collector on the Gitea host

The Gitea Actions workflow deploys a persistent `systemd --user` service. The
bot is pinned to `LIVE_MODE=quote`: it can collect paper outcomes and Jupiter
quotes, but it cannot sign or submit trades. CSV history, open paper positions,
memory, SQLite ML events, and candidate models live under
`$HOME/cryptobot-paper/state`, outside the checked-out release.

## One-time host setup

1. Install `act_runner` on the Gitea host and register it for this repository.
2. Run the runner as a dedicated, unprivileged Linux account (for example
   `cryptobot`). Configure the runner with the exact host-executor label
   `cryptobot-paper:host`; the workflow job uses `runs-on: cryptobot-paper`.
   Do not use a Docker executor: the service and its persistent files must live
   on the host.
3. Install Python 3 with `venv`, `tar`, and `systemd` user services available.
   Enable the user manager at boot, for example as an administrator:

   ```bash
   sudo loginctl enable-linger cryptobot
   ```

4. Ensure this account can access Gitea and that the runner is restricted to
   trusted repository workflows. The deploy workflow runs on pushes to `main`.
5. The first deployment creates `$HOME/cryptobot-paper/.env` with
   `LIVE_MODE=quote` if it does not exist. Optional RPC/Jupiter/GMGN settings
   can be added to that file on the host; keep it mode `600` and never commit
   it. The systemd unit forces `LIVE_MODE=quote` even if that file is edited.

After the runner is online, push to `main` or manually dispatch **Deploy
persistent paper bot**. The workflow installs requirements, stages a code
release, points durable data/model directories at persistent storage, then
enables/restarts the user service. A concurrency group prevents overlapping
deployments.

## Check the service on the host

Run these as the same Linux user that owns the runner:

```bash
systemctl --user status cryptobot-paper
journalctl --user -u cryptobot-paper -f
./cryptobot-paper/venv/bin/python -m ml.ml_base status
```

The current local collector is not automatically migrated or stopped by this
workflow. Do not run two collectors against the same data files. Once the host
service is confirmed and any desired local history is migrated, stop the local
bot to avoid split paper/ML datasets. A fresh host install starts with an empty
ML database and begins capturing only new decision-time features; legacy CSV
rows must not be backfilled as ML examples.
