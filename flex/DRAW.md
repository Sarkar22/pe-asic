# The draw

The three protocols of the flexibility trial, drawn from a public random value that didn't exist when the hardware
froze.

- **The hardware froze** with the tag `hw-freeze` on 2026-12-02 at 22:39 UTC (commit `34547b5`, with its
  [Release](https://github.com/Sarkar22/pe-asic/releases/tag/hw-freeze)).
- **The round was named after the tag**, in commit `ab4cc2b` on 2026-12-02 at 22:43 UTC: drand quicknet round
  34486475, due 2026-12-03 01:53:09 UTC. drand's latest round then was 34482677, and it answered "Requested future
  beacon" for 34486475. The judge, [`judge.py`](judge.py), was public from commit `a3bedff`, before the round too.
- **The round**, fetched on 2026-12-03 at 01:53:40 UTC from api.drand.sh and from drand.cloudflare.com, with identical
  replies:
  - randomness `ad5ec5fd38804f7a9361076780857eeddfc3c58549586928ce830b99de860744`
  - signature `a5b813f2ac6a518c064c0ac872e5271307e2d4ff8a89a4761f899c36602e1d840cecce8e1a2c76496dc3a08e1dc4e814`
- **The draw:** `python3 flex/draw.py ad5ec5fd38804f7a9361076780857eeddfc3c58549586928ce830b99de860744`, on the pool of 21
  (`decoders.csv`, unchanged since the tag), prints:

  ```
  dsi
  dali
  spdif
  ```

| Protocol | Our estimate before the draw ([PREDICTIONS.md](PREDICTIONS.md)) | Role | Riskiest point we named |
|---|---|---|---|
| [dsi](PREDICTIONS.md#dsi) | 0.90 | controller | framing: public descriptions disagree |
| [dali](PREDICTIONS.md#dali) | 0.95 | control device | the decoder's start rule |
| [spdif](PREDICTIONS.md#spdif) | 0.88 | transmitter at 22.05 kHz | keeping the send half fed for the whole stream |

To repeat it:

```sh
curl -s https://api.drand.sh/52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971/public/34486475
python3 flex/draw.py ad5ec5fd38804f7a9361076780857eeddfc3c58549586928ce830b99de860744
```

drand's own tools can check the round's signature against the quicknet public key.
