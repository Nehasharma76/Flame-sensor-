"""Charts for the Analytics tab + the audible alarm sound.

* :func:`sensor_history_figure` - temperature, smoke and fusion score of ONE room over time,
  with the warning / fire thresholds drawn as lines.
* :func:`score_overview_figure` - fusion score of every room side by side.
* :func:`alarm_wav` - a short three-beep alarm generated in memory (no audio file needed).
"""
from __future__ import annotations

import io
import math
import struct
import wave
from functools import lru_cache
from typing import Sequence

import plotly.graph_objects as go
from plotly.subplots import make_subplots

import config
from modules.fire_detection import FusionParams, SensorState

_STATUS_COLOR = {config.STATUS_NORMAL: "#16a34a", config.STATUS_WARNING: "#d97706", config.STATUS_FIRE: "#dc2626"}


def sensor_history_figure(state: SensorState, params: FusionParams | None = None, height: int = 520) -> go.Figure:
    """Three stacked live charts for one sensor node."""
    p = params or FusionParams()
    pts = list(state.history)
    x = [h.ts for h in pts]
    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=0.07,
                        subplot_titles=("Temperature (°C)", "Smoke - MQ-2 (ADC)", "Fusion score"))
    fig.add_trace(go.Scatter(x=x, y=[h.temp for h in pts], name="Temperature", line=dict(color="#ea580c")), 1, 1)
    fig.add_hline(y=p.temp_warn, line=dict(color="#d97706", dash="dot"), row=1, col=1)
    fig.add_hline(y=p.temp_fire, line=dict(color="#dc2626", dash="dot"), row=1, col=1)
    fig.add_trace(go.Scatter(x=x, y=[h.smoke for h in pts], name="Smoke", line=dict(color="#475569")), 2, 1)
    fig.add_hline(y=p.smoke_warn, line=dict(color="#d97706", dash="dot"), row=2, col=1)
    fig.add_hline(y=p.smoke_fire, line=dict(color="#dc2626", dash="dot"), row=2, col=1)
    fig.add_trace(go.Scatter(x=x, y=[h.score for h in pts], name="Score", fill="tozeroy",
                             line=dict(color="#7c3aed")), 3, 1)
    fig.add_hline(y=p.warn_score, line=dict(color="#d97706", dash="dot"), row=3, col=1)
    fig.add_hline(y=p.fire_score, line=dict(color="#dc2626", dash="dot"), row=3, col=1)
    fig.update_yaxes(range=[0, 1.05], row=3, col=1)
    # flame detections as red markers on the temperature chart
    flame_x = [h.ts for h in pts if h.flame == 1]
    if flame_x:
        fig.add_trace(go.Scatter(x=flame_x, y=[p.temp_warn] * len(flame_x), mode="markers", name="Flame seen",
                                 marker=dict(color="#dc2626", symbol="triangle-up", size=7)), 1, 1)
    fig.update_layout(height=height, margin=dict(l=10, r=10, t=40, b=10), showlegend=False,
                      paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)")
    return fig


def score_overview_figure(states: Sequence[SensorState], params: FusionParams | None = None) -> go.Figure:
    """Bar chart: current fusion score of every room."""
    p = params or FusionParams()
    fig = go.Figure(go.Bar(
        x=[s.sensor_id for s in states], y=[s.score for s in states],
        marker_color=[_STATUS_COLOR[s.status] for s in states],
        text=[s.status for s in states], textposition="outside"))
    fig.add_hline(y=p.warn_score, line=dict(color="#d97706", dash="dot"), annotation_text="warning")
    fig.add_hline(y=p.fire_score, line=dict(color="#dc2626", dash="dot"), annotation_text="fire")
    fig.update_yaxes(range=[0, 1.15], title="fusion score")
    fig.update_layout(height=300, margin=dict(l=10, r=10, t=10, b=10),
                      paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)")
    return fig


@lru_cache(maxsize=1)
def alarm_wav() -> bytes:
    """Three short 880 Hz beeps as a WAV file (generated once, kept in memory)."""
    rate, beep, gap = 16000, 0.22, 0.12
    frames = bytearray()
    for _ in range(3):
        for i in range(int(rate * beep)):
            fade = min(1.0, i / 200, (rate * beep - i) / 200)
            frames += struct.pack("<h", int(14000 * fade * math.sin(2 * math.pi * 880 * i / rate)))
        frames += b"\x00\x00" * int(rate * gap)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))
    return buf.getvalue()
