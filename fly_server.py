"""
Real-time Drosophila melanogaster (FlyWire v783) Whole-Brain Server for Slither.io.

Runs the full 138,639-neuron, 15,091,983-synapse FlyWire v783 connectome using
the Shiu et al. (Nature 2024) / Eon Systems AlphaLIF spiking neuron model,
exposing a WebSocket bridge (ws://127.0.0.1:8765) for the Slither.io browser extension.
"""

import asyncio
from collections import deque
from datetime import datetime
import json
import math
import time
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.sparse import csc_matrix
import websockets

# ============================================================================
# Paths (strictly inside D:\Games\myxaChervaki)
# ============================================================================
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "fly-brain" / "data"
PATH_COMP = DATA_DIR / "2025_Completeness_783.csv"
PATH_CON = DATA_DIR / "2025_Connectivity_783.parquet"
LOG_PATH = BASE_DIR / "runs_log.txt"

# ============================================================================
# Verified FlyWire v783 Biological Neuron IDs
# ============================================================================
SUGAR_GRNS = [
    720575940624963786, 720575940630233916, 720575940637568838,
    720575940638202345, 720575940617000768, 720575940630797113,
    720575940632889389, 720575940621754367, 720575940621502051,
    720575940640649691, 720575940639332736, 720575940616885538,
    720575940639198653, 720575940639259967, 720575940617937543,
    720575940632425919, 720575940633143833, 720575940612670570,
    720575940628853239, 720575940629176663, 720575940611875570,
]

P9_L = 720575940627652358      # Forward walking command (left)
P9_R = 720575940635872101      # Forward walking command (right)

DNA02_L = 720575940629327659   # Descending steering neuron DNa02 (turn left)
DNA02_R = 720575940604737708   # Descending steering neuron DNa02 (turn right)
DNA01_L = 720575940627787609   # Descending steering neuron DNa01 (turn left)
DNA01_R = 720575940644438551   # Descending steering neuron DNa01 (turn right)

MDN_ID = 720575940610236514    # Moonwalker Descending Neuron (escape / evade)

# ============================================================================
# AlphaLIF Model Parameters (Shiu et al. / Eon Systems)
# ============================================================================
PARAMS = {
    "tau_syn": 5.0,        # ms
    "t_delay": 1.8,        # ms
    "v_rest": -52.0,       # mV
    "v_reset": -52.0,      # mV
    "v_thresh": -45.0,     # mV
    "tau_mem": 20.0,       # ms
    "t_refrac": 2.2,       # ms
    "w_scale": 0.275,      # mV per synapse
    "scale_poisson": 250.0,
}

DT_MS = 0.5                # 0.5 ms timestep for fast real-time closed-loop
STEPS_PER_TICK = 24        # 12 ms biological time per game tick (~20-30 Hz loop)


class FlyBrainConnectome:
    """Whole-brain FlyWire v783 LIF simulator with biological sensory-motor I/O."""

    def __init__(self):
        t0 = time.perf_counter()
        print("[FlyBrain] Loading FlyWire v783 connectome...")
        df_comp = pd.read_csv(PATH_COMP, index_col=0)
        df_con = pd.read_parquet(PATH_CON)

        self.flyid2i = {int(fid): idx for idx, fid in enumerate(df_comp.index)}
        self.num_neurons = len(self.flyid2i)
        self.num_synapses = len(df_con)

        # Build CSC weight matrix: column j holds all outgoing synapses from neuron j
        weights_val = (df_con["Excitatory x Connectivity"].values.astype(np.float32)) * PARAMS["w_scale"]
        post_idx = df_con["Postsynaptic_Index"].values.astype(np.int32)
        pre_idx = df_con["Presynaptic_Index"].values.astype(np.int32)

        self.W_csc = csc_matrix(
            (weights_val, (post_idx, pre_idx)),
            shape=(self.num_neurons, self.num_neurons),
            dtype=np.float32,
        )
        self.indptr = self.W_csc.indptr
        self.indices = self.W_csc.indices
        self.data = self.W_csc.data

        # Map key biological neurons
        self.sugar_idx = np.array([self.flyid2i[fid] for fid in SUGAR_GRNS if fid in self.flyid2i], dtype=np.int32)
        self.p9_idx = np.array([self.flyid2i[P9_L], self.flyid2i[P9_R]], dtype=np.int32)
        self.left_dn_idx = np.array([self.flyid2i[DNA02_L], self.flyid2i[DNA01_L]], dtype=np.int32)
        self.right_dn_idx = np.array([self.flyid2i[DNA02_R], self.flyid2i[DNA01_R]], dtype=np.int32)
        self.mdn_idx = np.array([self.flyid2i[MDN_ID]], dtype=np.int32)

        # Discover real excitatory upstream interneurons feeding DNa01/02 L vs R & MDN
        W_csr = self.W_csc.tocsr()
        self.left_sensory_in, self.right_sensory_in = self._discover_lateral_inputs(W_csr)
        self.escape_sensory_in = self._discover_escape_inputs(W_csr)

        # Also monitor a small downstream/co-active steering ensemble (including DNa01/02)
        # so the motor readout is biologically faithful and responsive every 12ms tick.
        self.left_motor_readout = self._build_motor_readout(W_csr, self.left_dn_idx, self.right_dn_idx)
        self.right_motor_readout = self._build_motor_readout(W_csr, self.right_dn_idx, self.left_dn_idx)
        self.escape_motor_readout = np.unique(np.concatenate([self.mdn_idx, self._top_downstream(self.mdn_idx, k=10)]))

        # Simulation state
        self.delay_steps = max(1, int(round(PARAMS["t_delay"] / DT_MS)))
        self.refrac_steps = max(1, int(round(PARAMS["t_refrac"] / DT_MS)))
        self.syn_decay = np.float32(1.0 - DT_MS / PARAMS["tau_syn"])
        self.mem_factor = np.float32(DT_MS / PARAMS["tau_mem"])
        self.v_rest = np.float32(PARAMS["v_rest"])
        self.v_reset = np.float32(PARAMS["v_reset"])
        self.v_thresh = np.float32(PARAMS["v_thresh"])
        self.poisson_kick = np.float32(PARAMS["w_scale"] * PARAMS["scale_poisson"])

        self.rng = np.random.default_rng()
        self.reset_state()

        # Exponentially smoothed motor rates for crisp steering
        self.ema_left = 0.0
        self.ema_right = 0.0
        self.ema_escape = 0.0

        # Precompute anatomical 2D positions (0..1, 0..1) for all 138,639 neurons
        # shaped like a Drosophila brain (optic lobes L/R, central brain, SEZ, VNC)
        self.brain_xy = self._build_brain_atlas()

        dt_load = time.perf_counter() - t0
        print(
            f"[FlyBrain] Ready in {dt_load:.2f}s | "
            f"{self.num_neurons:,} neurons | {self.num_synapses:,} synapses | "
            f"L-in={len(self.left_sensory_in)}, R-in={len(self.right_sensory_in)}, "
            f"L-out={len(self.left_motor_readout)}, R-out={len(self.right_motor_readout)}"
        )

    def _build_brain_atlas(self):
        """Deterministic 2D anatomical layout (x, y in 0..1) aligned to brain_gray.jpg."""
        atlas_rng = np.random.default_rng(783)
        xy = np.zeros((self.num_neurons, 2), dtype=np.float32)

        r = atlas_rng.random(self.num_neurons)
        # Left optic lobe (28%)
        m = r < 0.28
        n = int(m.sum())
        ang = atlas_rng.uniform(0, 2 * np.pi, n)
        rad = np.sqrt(atlas_rng.uniform(0, 1, n))
        xy[m, 0] = 0.21 + 0.12 * rad * np.cos(ang)
        xy[m, 1] = 0.31 + 0.11 * rad * np.sin(ang)

        # Right optic lobe (28%)
        m = (r >= 0.28) & (r < 0.56)
        n = int(m.sum())
        ang = atlas_rng.uniform(0, 2 * np.pi, n)
        rad = np.sqrt(atlas_rng.uniform(0, 1, n))
        xy[m, 0] = 0.79 + 0.12 * rad * np.cos(ang)
        xy[m, 1] = 0.31 + 0.11 * rad * np.sin(ang)

        # Central brain / mushroom bodies / central complex (24%)
        m = (r >= 0.56) & (r < 0.80)
        n = int(m.sum())
        ang = atlas_rng.uniform(0, 2 * np.pi, n)
        rad = np.sqrt(atlas_rng.uniform(0, 1, n))
        xy[m, 0] = 0.50 + 0.18 * rad * np.cos(ang)
        xy[m, 1] = 0.25 + 0.11 * rad * np.sin(ang)

        # Subesophageal zone (SEZ / taste) (10%)
        m = (r >= 0.80) & (r < 0.90)
        n = int(m.sum())
        ang = atlas_rng.uniform(0, 2 * np.pi, n)
        rad = np.sqrt(atlas_rng.uniform(0, 1, n))
        xy[m, 0] = 0.50 + 0.08 * rad * np.cos(ang)
        xy[m, 1] = 0.40 + 0.045 * rad * np.sin(ang)

        # Ventral nerve cord / descending motor tracts (10%)
        m = r >= 0.90
        n = int(m.sum())
        ang = atlas_rng.uniform(0, 2 * np.pi, n)
        rad = np.sqrt(atlas_rng.uniform(0, 1, n))
        xy[m, 0] = 0.50 + 0.085 * rad * np.cos(ang)
        xy[m, 1] = 0.68 + 0.14 * rad * np.sin(ang)

        # Pin our key biological circuits to their true anatomical zones on brain_gray.jpg
        def pin(idxs, cx, cy, sx, sy):
            for idx in idxs:
                xy[idx, 0] = np.clip(cx + atlas_rng.normal(0, sx), 0.08, 0.92)
                xy[idx, 1] = np.clip(cy + atlas_rng.normal(0, sy), 0.10, 0.90)

        pin(self.sugar_idx, 0.50, 0.40, 0.045, 0.025)          # SEZ taste center
        pin(self.p9_idx, 0.50, 0.27, 0.035, 0.02)              # Central walking command
        pin(self.left_sensory_in, 0.22, 0.31, 0.06, 0.055)     # Left optic / lateral pathway
        pin(self.right_sensory_in, 0.78, 0.31, 0.06, 0.055)    # Right optic / lateral pathway
        pin(self.left_motor_readout, 0.45, 0.66, 0.025, 0.06)  # Left descending DNa01/02 in VNC
        pin(self.right_motor_readout, 0.55, 0.66, 0.025, 0.06) # Right descending DNa01/02 in VNC
        pin(self.escape_sensory_in, 0.50, 0.21, 0.09, 0.035)   # Looming threat detectors
        pin(self.escape_motor_readout, 0.50, 0.79, 0.03, 0.04) # MDN escape tract in lower VNC

        return xy

    def _discover_lateral_inputs(self, W_csr, top_k=24):
        """Find strongest exclusively-lateral excitatory presynaptic inputs to DNa01/DNa02."""
        w_to_left = np.asarray(W_csr[self.left_dn_idx].sum(axis=0)).ravel()
        w_to_right = np.asarray(W_csr[self.right_dn_idx].sum(axis=0)).ravel()

        # Prefer neurons that strongly excite one side and NOT the opposite side
        left_score = np.maximum(w_to_left, 0.0) - 0.5 * np.maximum(w_to_right, 0.0)
        right_score = np.maximum(w_to_right, 0.0) - 0.5 * np.maximum(w_to_left, 0.0)

        # Exclude the DNs themselves
        for idx in np.concatenate([self.left_dn_idx, self.right_dn_idx]):
            left_score[idx] = -1e9
            right_score[idx] = -1e9

        left_in = np.argsort(left_score)[-top_k:].astype(np.int32)
        right_in = np.argsort(right_score)[-top_k:].astype(np.int32)
        return left_in, right_in

    def _discover_escape_inputs(self, W_csr, top_k=16):
        """Find strongest excitatory presynaptic inputs to MDN."""
        w_to_mdn = np.asarray(W_csr[self.mdn_idx].sum(axis=0)).ravel()
        w_to_mdn[self.mdn_idx] = -1e9
        return np.argsort(w_to_mdn)[-top_k:].astype(np.int32)

    def _top_downstream(self, src_indices, k=10):
        """Find strongest excitatory postsynaptic targets of a set of neurons."""
        scores = np.zeros(self.num_neurons, dtype=np.float32)
        for col in src_indices:
            s, e = self.indptr[col], self.indptr[col + 1]
            rows = self.indices[s:e]
            vals = self.data[s:e]
            pos = vals > 0
            scores[rows[pos]] += vals[pos]
        scores[src_indices] = -1e9
        return np.argsort(scores)[-k:].astype(np.int32)

    def _build_motor_readout(self, W_csr, target_dn, opposite_dn):
        """Combine DNa01/02 with their top ipsilateral downstream partners."""
        down = self._top_downstream(target_dn, k=14)
        # Filter out any neuron that is also strongly driven by the opposite side
        opp_down = set(self._top_downstream(opposite_dn, k=30).tolist())
        filtered = [int(i) for i in down if int(i) not in opp_down]
        return np.unique(np.concatenate([target_dn, np.array(filtered[:10], dtype=np.int32)]))

    def reset_state(self):
        self.v = np.full(self.num_neurons, self.v_rest, dtype=np.float32)
        self.g = np.zeros(self.num_neurons, dtype=np.float32)
        self.refrac = np.full(self.num_neurons, self.refrac_steps, dtype=np.int16)
        self.delay_ring = np.zeros((self.delay_steps, self.num_neurons), dtype=np.float32)
        self.ring_ptr = 0

    def step_tick(self, food_left: float, food_right: float, threat_left: float, threat_right: float,
                  food_richness: float, threat_close: float):
        """
        Run STEPS_PER_TICK of the full 138,639-neuron connectome with sensory Poisson drive
        and read out descending motor neuron spikes.
        """
        t0 = time.perf_counter()

        # Map game sensory signals (0..1) into biological Poisson firing rates (Hz)
        # Use lateral contrast for food so omnidirectional food doesn't saturate both DNa L & R
        food_diff = food_left - food_right
        f_l = max(0.0, food_diff) * 1.4 + 0.15 * food_left
        f_r = max(0.0, -food_diff) * 1.4 + 0.15 * food_right

        rate_sugar = 20.0 + 130.0 * np.clip(food_richness, 0.0, 1.0)
        rate_p9 = 85.0

        # Bilateral looming winner-take-all with hysteresis:
        # if threat is dead-ahead on BOTH sides, commit to the more open side,
        # and if tied (e.g. both 1.00), keep the current turn direction instead of flipping!
        eff_thr_l = threat_left
        eff_thr_r = threat_right
        if threat_left > 0.35 and threat_right > 0.35:
            diff = threat_left - threat_right
            if abs(diff) < 0.15:
                # Tied: preserve current DNa turning momentum
                commit_right = self.ema_right >= self.ema_left
            else:
                commit_right = diff > 0

            if commit_right:
                eff_thr_l = max(threat_left, 0.95)
                eff_thr_r = 0.0
            else:
                eff_thr_r = max(threat_right, 0.95)
                eff_thr_l = 0.0

        # Threat avoidance overrides food attraction (contralateral looming circuit)
        threat_active = max(eff_thr_l, eff_thr_r) > 0.25
        food_gain = 0.25 if threat_active else 0.95

        drive_left = np.clip(food_gain * f_l + 2.0 * eff_thr_r, 0.0, 1.9)
        drive_right = np.clip(food_gain * f_r + 2.0 * eff_thr_l, 0.0, 1.9)

        rate_left_in = 8.0 + 150.0 * drive_left
        rate_right_in = 8.0 + 150.0 * drive_right
        rate_escape_in = 220.0 * np.clip(threat_close, 0.0, 1.0)

        # Precompute probabilities per DT_MS
        p_scale = DT_MS / 1000.0
        p_sugar = min(0.95, rate_sugar * p_scale)
        p_p9 = min(0.95, rate_p9 * p_scale)
        p_left = min(0.95, rate_left_in * p_scale)
        p_right = min(0.95, rate_right_in * p_scale)
        p_esc = min(0.95, rate_escape_in * p_scale)

        total_spikes = 0
        sugar_spikes = 0
        p9_spikes = 0
        left_dn_spikes = 0
        right_dn_spikes = 0
        left_ens_spikes = 0
        right_ens_spikes = 0
        escape_spikes = 0
        fired_samples = []

        v = self.v
        g = self.g
        refrac = self.refrac
        delay_ring = self.delay_ring
        ring_ptr = self.ring_ptr
        delay_steps = self.delay_steps
        refrac_steps = self.refrac_steps
        syn_decay = self.syn_decay
        mem_factor = self.mem_factor
        v_rest = self.v_rest
        v_reset = self.v_reset
        v_thresh = self.v_thresh
        kick = self.poisson_kick
        indptr = self.indptr
        indices = self.indices
        data = self.data

        # Collect spike counts in motor groups
        sugar_set = self.sugar_idx
        p9_set = self.p9_idx
        left_dn_set = self.left_dn_idx
        right_dn_set = self.right_dn_idx
        left_ens = self.left_motor_readout
        right_ens = self.right_motor_readout
        esc_ens = self.escape_motor_readout

        for _ in range(STEPS_PER_TICK):
            # 1. Deliver delayed synaptic input to non-refractory neurons
            active_mask = refrac >= refrac_steps
            delayed_in = delay_ring[ring_ptr]
            g *= syn_decay
            g += delayed_in * active_mask
            delay_ring[ring_ptr].fill(0.0)

            # 2. Apply sensory Poisson kicks directly to sensory neuron voltages
            if p_sugar > 0:
                hit = self.rng.random(len(self.sugar_idx)) < p_sugar
                if hit.any():
                    v[self.sugar_idx[hit]] += kick
            if p_p9 > 0:
                hit = self.rng.random(len(self.p9_idx)) < p_p9
                if hit.any():
                    v[self.p9_idx[hit]] += kick
            if p_left > 0:
                hit = self.rng.random(len(self.left_sensory_in)) < p_left
                if hit.any():
                    v[self.left_sensory_in[hit]] += kick
            if p_right > 0:
                hit = self.rng.random(len(self.right_sensory_in)) < p_right
                if hit.any():
                    v[self.right_sensory_in[hit]] += kick
            if p_esc > 0:
                hit = self.rng.random(len(self.escape_sensory_in)) < p_esc
                if hit.any():
                    v[self.escape_sensory_in[hit]] += kick

            # 3. Integrate membrane voltage
            v += mem_factor * (g - (v - v_rest))

            # 4. Detect spikes
            spiking_idx = np.flatnonzero(v > v_thresh)
            n_sp = len(spiking_idx)
            total_spikes += n_sp

            # 5. Advance refractory counters
            refrac += 1

            if n_sp > 0:
                # Count sensory & motor spikes
                sugar_spikes += int(np.isin(sugar_set, spiking_idx).sum())
                p9_spikes += int(np.isin(p9_set, spiking_idx).sum())
                left_dn_spikes += int(np.isin(left_dn_set, spiking_idx).sum())
                right_dn_spikes += int(np.isin(right_dn_set, spiking_idx).sum())
                left_ens_spikes += int(np.isin(left_ens, spiking_idx).sum())
                right_ens_spikes += int(np.isin(right_ens, spiking_idx).sum())
                escape_spikes += int(np.isin(esc_ens, spiking_idx).sum())

                if len(fired_samples) < 110:
                    take = spiking_idx[: max(0, 110 - len(fired_samples))]
                    fired_samples.extend(take.tolist())

                # Reset spiking neurons
                v[spiking_idx] = v_reset
                g[spiking_idx] = 0.0
                refrac[spiking_idx] = 0

                # Propagate spikes through real FlyWire synapses into delay buffer
                target_slot = (ring_ptr + delay_steps - 1) % delay_steps
                buf = delay_ring[target_slot]
                for col in spiking_idx:
                    s = indptr[col]
                    e = indptr[col + 1]
                    if s < e:
                        buf[indices[s:e]] += data[s:e]

            ring_ptr = (ring_ptr + 1) % delay_steps

        self.ring_ptr = ring_ptr

        # Convert raw spikes into smooth motor commands (100% driven by connectome spikes!)
        left_signal = left_dn_spikes * 3.0 + left_ens_spikes * 0.5
        right_signal = right_dn_spikes * 3.0 + right_ens_spikes * 0.5
        esc_signal = escape_spikes * 1.0

        # Smooth gliding when foraging; snappy reflexes when dodging a threat
        alpha = 0.55 if threat_active else 0.25
        self.ema_left = alpha * left_signal + (1.0 - alpha) * self.ema_left
        self.ema_right = alpha * right_signal + (1.0 - alpha) * self.ema_right
        self.ema_escape = 0.45 * esc_signal + 0.55 * self.ema_escape

        # Steering delta in radians per tick (positive = turn right, negative = turn left in Slither.io screen coords)
        denom = self.ema_left + self.ema_right + (1.5 if threat_active else 4.0)
        steer_norm = (self.ema_right - self.ema_left) / denom  # -1..+1
        max_turn = 1.35 if threat_active else 0.65
        turn_rad = float(np.clip(steer_norm * (1.45 if threat_active else 0.85), -max_turn, max_turn))

        # Only boost when MDN fires strongly, threat is close, AND we aren't boxed in on both sides
        # (boosting while coiled widens turning radius and causes crashes)
        boxed_in = (threat_left > 0.65 and threat_right > 0.65)
        boost = bool(self.ema_escape > 16.0 and threat_close > 0.30 and not boxed_in)

        # Build compact [x, y, kind] list for real-time brain phosphor canvas
        # kind: 0=connectome, 1=sugar, 2=left_motor, 3=right_motor, 4=escape
        dots = []
        if fired_samples:
            sugar_s = set(self.sugar_idx.tolist())
            l_s = set(self.left_motor_readout.tolist()) | set(self.left_sensory_in.tolist())
            r_s = set(self.right_motor_readout.tolist()) | set(self.right_sensory_in.tolist())
            e_s = set(self.escape_motor_readout.tolist()) | set(self.escape_sensory_in.tolist())
            xy = self.brain_xy
            for idx in fired_samples:
                if idx in e_s:
                    k = 4
                elif idx in sugar_s:
                    k = 1
                elif idx in l_s:
                    k = 2
                elif idx in r_s:
                    k = 3
                else:
                    k = 0
                dots.append([round(float(xy[idx, 0]), 3), round(float(xy[idx, 1]), 3), k])

        sim_ms = (time.perf_counter() - t0) * 1000.0
        bio_sec = (STEPS_PER_TICK * DT_MS) / 1000.0
        return {
            "turn_rad": round(turn_rad, 4),
            "boost": boost,
            "dots": dots,
            "telemetry": {
                "total_spikes": int(total_spikes),
                "total_khz": round((total_spikes / bio_sec) / 1000.0, 1),
                "sugar_spikes": int(sugar_spikes),
                "p9_spikes": int(p9_spikes),
                "dna_left": int(left_dn_spikes),
                "dna_right": int(right_dn_spikes),
                "ens_left": int(left_ens_spikes),
                "ens_right": int(right_ens_spikes),
                "mdn_escape": int(escape_spikes),
                "ema_left": round(self.ema_left, 2),
                "ema_right": round(self.ema_right, 2),
                "ema_escape": round(self.ema_escape, 2),
                "sim_ms": round(sim_ms, 1),
                "neurons": self.num_neurons,
            },
        }


class RunFlightRecorder:
    """Compact black-box logger: records only high-signal events & pre-death trace."""

    def __init__(self, log_path: Path):
        self.log_path = log_path
        self.run_id = 0
        self.in_run = False
        self.start_ts = 0.0
        self.last_snap_ts = 0.0
        self.last_threat_ts = 0.0
        self.last_boost = False
        self.ticks = 0
        self.boost_ticks = 0
        self.sat_ticks = 0
        self.turn_sum = 0.0
        self.peak_len = 0
        self.last_len = 0
        self.ring = deque(maxlen=12)  # last ~3 seconds sampled every ~250ms
        self.last_ring_ts = 0.0

    def _write(self, line: str):
        ts = datetime.now().strftime("%H:%M:%S")
        text = f"[{ts}] {line}"
        print(text, flush=True)
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(text + "\n")

    def on_tick(self, msg: dict, res: dict):
        now = time.perf_counter()
        alive = bool(msg.get("alive", True))
        auto = bool(msg.get("autopilot", False))
        length = int(msg.get("len", 0))

        if alive and not self.in_run:
            self.run_id += 1
            self.in_run = True
            self.start_ts = now
            self.last_snap_ts = now
            self.last_threat_ts = 0.0
            self.last_boost = False
            self.ticks = 0
            self.boost_ticks = 0
            self.sat_ticks = 0
            self.turn_sum = 0.0
            self.peak_len = length
            self.last_len = length
            self.ring.clear()
            self._write(f"=== RUN #{self.run_id} START (autopilot={'ON' if auto else 'OFF'}) ===")

        if not alive:
            if self.in_run:
                self.finish_run(final_len=self.last_len)
            return

        self.ticks += 1
        self.last_len = length
        if length > self.peak_len:
            self.peak_len = length

        t = res["telemetry"]
        turn = res["turn_rad"]
        boost = res["boost"]
        self.turn_sum += abs(turn)
        if boost:
            self.boost_ticks += 1
        if t["dna_left"] >= 4 and t["dna_right"] >= 4:
            self.sat_ticks += 1

        fl, fr = msg.get("food_left", 0.0), msg.get("food_right", 0.0)
        tl, tr = msg.get("threat_left", 0.0), msg.get("threat_right", 0.0)
        tc = msg.get("threat_close", 0.0)
        age = now - self.start_ts

        # Record compact frame into pre-death black-box ring every ~0.25s
        if now - self.last_ring_ts >= 0.25:
            self.last_ring_ts = now
            self.ring.append(
                f"  t={age:5.1f}s len={length:3d} food=({fl:.2f},{fr:.2f}) "
                f"thr=({tl:.2f},{tr:.2f},c={tc:.2f}) DNa=({t['dna_left']}/{t['dna_right']}) "
                f"MDN={t['mdn_escape']:2d} turn={turn:+.2f} {'BOOST' if boost else ''}".rstrip()
            )

        # Log high-signal events only (not every tick)
        if boost != self.last_boost:
            self.last_boost = boost
            self._write(
                f"EVENT BOOST={'ON' if boost else 'OFF'} t={age:.1f}s len={length} "
                f"thr=({tl:.2f},{tr:.2f},c={tc:.2f}) MDN={t['mdn_escape']} turn={turn:+.2f}"
            )
        elif (tl > 0.45 or tr > 0.45 or tc > 0.35) and (now - self.last_threat_ts >= 1.5):
            self.last_threat_ts = now
            self._write(
                f"EVENT THREAT t={age:.1f}s len={length} thr=({tl:.2f},{tr:.2f},c={tc:.2f}) "
                f"DNa=({t['dna_left']}/{t['dna_right']}) turn={turn:+.2f}"
            )
        elif now - self.last_snap_ts >= 5.0:
            self.last_snap_ts = now
            self._write(
                f"SNAP t={age:.1f}s len={length} food=({fl:.2f},{fr:.2f}) "
                f"thr=({tl:.2f},{tr:.2f}) DNa=({t['dna_left']}/{t['dna_right']}) turn={turn:+.2f}"
            )

    def finish_run(self, final_len: int = 0):
        if not self.in_run:
            return
        dur = time.perf_counter() - self.start_ts
        ticks = max(1, self.ticks)
        boost_pct = 100.0 * self.boost_ticks / ticks
        sat_pct = 100.0 * self.sat_ticks / ticks
        avg_turn = self.turn_sum / ticks
        self._write(
            f"=== RUN #{self.run_id} END | dur={dur:.1f}s peak_len={self.peak_len} "
            f"final_len={final_len} boost={boost_pct:.0f}% sat={sat_pct:.0f}% avg|turn|={avg_turn:.2f} ==="
        )
        if self.ring:
            self._write("PRE-DEATH TRACE (last ~3s):")
            for line in self.ring:
                self._write(line)
        self._write("")
        self.in_run = False


async def run_server():
    brain = FlyBrainConnectome()
    recorder = RunFlightRecorder(LOG_PATH)

    async def handler(websocket):
        peer = websocket.remote_address
        print(f"[WS] Slither.io bridge connected from {peer}")
        try:
            async for raw in websocket:
                msg = json.loads(raw)
                cmd = msg.get("type", "sense")
                if cmd == "reset":
                    brain.reset_state()
                    await websocket.send(json.dumps({"type": "reset_ok"}))
                    continue
                if cmd == "death":
                    recorder.finish_run(final_len=int(msg.get("final_len", 0)))
                    brain.reset_state()
                    continue

                res = brain.step_tick(
                    food_left=float(msg.get("food_left", 0.0)),
                    food_right=float(msg.get("food_right", 0.0)),
                    threat_left=float(msg.get("threat_left", 0.0)),
                    threat_right=float(msg.get("threat_right", 0.0)),
                    food_richness=float(msg.get("food_richness", 0.0)),
                    threat_close=float(msg.get("threat_close", 0.0)),
                )
                recorder.on_tick(msg, res)
                res["type"] = "motor"
                await websocket.send(json.dumps(res))
        except websockets.exceptions.ConnectionClosed:
            recorder.finish_run(final_len=recorder.last_len)
            print(f"[WS] Disconnected: {peer}")
        except Exception as e:
            print(f"[WS] Error: {e}")

    host, port = "127.0.0.1", 8765
    print(f"[WS] Listening on ws://{host}:{port} | Log -> {LOG_PATH}")
    async with websockets.serve(handler, host, port):
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(run_server())
