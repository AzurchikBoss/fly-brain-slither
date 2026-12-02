# Drosophila 783 — Fly Brain Plays Slither.io

A real-time whole-brain emulation of an adult *Drosophila melanogaster* (**138,639 neurons**, **15,091,983 synapses** from the [FlyWire v783](https://flywire.ai/) connectome) playing live **Slither.io** against human players in the browser.

**No reinforcement learning. No LLM. No trained weights.** Steering and evasion emerge directly from biological Leaky Integrate-and-Fire (AlphaLIF) spike propagation through the fruit fly's actual synaptic wiring.

---

## Live Results (Public Slither.io Servers)

| Run | Survival Time | Peak Length | Avg Tick Latency |
| --- | --- | --- | --- |
| #1 | **8m 19s** (`499.2s`) | **2,481** | ~18 ms (CPU) |
| #2 | **7m 47s** (`466.8s`) | **2,110** | ~18 ms (CPU) |
| #3 | **1m 49s** (`109.1s`) | **344** | ~18 ms (CPU) |

---

## How It Works

```
Slither.io (Browser Extension, 20 Hz)
  ├── Food pellets (left/right contrast) ──► Sugar GRNs (21 neurons) + lateral steering inputs
  ├── Enemy snakes & arena wall          ──► Contralateral looming avoidance + MDN escape inputs
  └── Baseline tonic drive               ──► P9 forward walking neurons (L/R)
                    │
                    ▼  WebSocket (ws://127.0.0.1:8765)
FlyWire v783 Whole-Brain AlphaLIF Engine (fly_server.py)
  ├── 138,639 biological neurons, 15,091,983 synapses (CSC sparse propagation)
  ├── Shiu et al. (Nature 2024) LIF equations (tau_mem=20ms, tau_syn=5ms, delay=1.8ms)
  └── 12 ms biological time simulated per game tick (~15–20 ms wall-clock on CPU)
                    │
                    ▼  Descending Motor Spike Readout
  ├── DNa01 / DNa02 Left  ──► Turn Left
  ├── DNa01 / DNa02 Right ──► Turn Right
  └── MDN (Moonwalker)    ──► Emergency Escape Boost
```

### Verified FlyWire v783 Neuron IDs Used

* **Sugar GRNs (21 neurons):** taste/foraging sensory drive in the SEZ.
* **P9 (`720575940627652358`, `720575940635872101`):** bilateral forward-walking command neurons.
* **DNa02 (`720575940629327659` L, `720575940604737708` R) & DNa01 (`720575940627787609` L, `720575940644438551` R):** descending steering neurons driving left/right turns.
* **MDN (`720575940610236514`):** Moonwalker Descending Neuron for close-range escape boost.

The browser extension also renders a minimal right-side telemetry overlay showing real-time firing neurons mapped onto a monochrome *Drosophila* brain, circuit spike rates, sensory/motor traces, and a black-box flight recorder (`runs_log.txt`).

---

## Quick Start

### 1. Setup (Windows)

```bash
git clone https://github.com/aivahno60-star/fly-brain-slither.git
cd fly-brain-slither
setup.bat
```

*(On Linux/macOS: clone `https://github.com/eonsystemspbc/fly-brain.git --depth 1` into `fly-brain/`, create a Python 3.11+ venv, and run `pip install -r requirements.txt`.)*

### 2. Start the Brain Server

Double-click `start_fly.bat` (or run `python fly_server.py`).
The connectome loads in ~1.5 seconds and listens on `ws://127.0.0.1:8765`.

### 3. Load the Browser Extension (Chrome / Edge / Brave)

1. Open `chrome://extensions` (or `edge://extensions`).
2. Enable **Developer mode**.
3. Click **Load unpacked** and select the `extension/` folder.
4. Open [slither.io](http://slither.io) / [slither.com/io](http://slither.com/io), join a game, and press **`F8`** to hand control to the fly brain.

---

## Project Structure

```
├── fly_server.py           # Whole-brain FlyWire v783 AlphaLIF simulator + WebSocket server + flight recorder
├── extension/
│   ├── manifest.json       # Chrome/Edge Manifest V3 extension (MAIN world)
│   ├── fly_bridge.js       # Slither.io sensory extraction, motor control, and live brain HUD
│   ├── brain_asset.js      # Embedded monochrome Drosophila brain backdrop
│   └── brain_gray.jpg      # Reference monochrome brain morphology asset
├── setup.bat               # One-click Windows setup (clones connectome + venv)
├── start_fly.bat           # Launch the brain server
└── requirements.txt        # Python dependencies
```

---

## Credits & References

* **FlyWire Connectome (v783):** Dorkenwald et al., *Nature* 2024 — [flywire.ai](https://flywire.ai/)
* **Whole-Brain LIF Model:** Shiu et al., *Nature* 2024 — [philshiu/Drosophila_brain_model](https://github.com/philshiu/Drosophila_brain_model)
* **Connectome Packaging & Benchmarks:** Eon Systems — [eonsystemspbc/fly-brain](https://github.com/eonsystemspbc/fly-brain)
