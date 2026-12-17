from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle, KeepTogether, ListFlowable, ListItem, PageBreak
from reportlab.lib.enums import TA_CENTER


def _fmt_time(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    seconds = max(0, int(round(float(seconds))))
    m = seconds // 60
    s = seconds % 60
    return f"{m:02d}:{s:02d}"


def export_json(setlist: dict, items: list[dict], transitions: list[dict]) -> str:
    return json.dumps({"setlist": setlist, "items": items, "transitions": transitions}, indent=2)


def export_csv(items: list[dict]) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["#", "Artist", "Title", "BPM", "Key", "Camelot", "Energy", "Duration", "Mix In", "Mix Out", "File"])
    for i, it in enumerate(items, 1):
        t = it["track"]
        cues = {c.get("kind"): c.get("time") for c in t.get("cues", [])}
        mix_in = cues.get("mix_in")
        mix_out = cues.get("mix_out")
        w.writerow([
            i, t.get("artist") or "", t.get("title") or "", t.get("bpm") or "", t.get("musical_key") or "",
            t.get("camelot") or "", t.get("energy") or "", _fmt_time(t.get("duration")), _fmt_time(mix_in), _fmt_time(mix_out), t.get("path") or ""
        ])
    return out.getvalue()


def export_m3u8(items: list[dict]) -> str:
    lines = ["#EXTM3U"]
    for it in items:
        t = it["track"]
        dur = int(round(float(t.get("duration") or 0)))
        artist = t.get("artist") or ""
        title = t.get("title") or t.get("filename") or "Track"
        display = f"{artist} - {title}" if artist else title
        lines.append(f"#EXTINF:{dur},{display}")
        lines.append(t.get("path") or "")
    return "\n".join(lines) + "\n"


def export_rekordbox_xml(items: list[dict]) -> str:
    # Minimal Rekordbox XML (DJ_PLAYLISTS)
    def esc(s: Any) -> str:
        return (str(s) if s is not None else "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<DJ_PLAYLISTS Version="1.0.0">',
             '  <PRODUCT Name="DeckPrep" Version="0.1.0" Company="DeckPrep"/>',
             '  <COLLECTION Entries="%d">' % len(items)]
    for i, it in enumerate(items, 1):
        t = it["track"]
        loc = Path(t.get("path") or "").resolve().as_uri()
        lines.append(f'    <TRACK TrackID="{i}" Name="{esc(t.get("title") or t.get("filename"))}" Artist="{esc(t.get("artist") or "")}" Album="{esc(t.get("album") or "")}" AverageBpm="{esc(t.get("bpm") or 0)}" Tonality="{esc(t.get("camelot") or "")}" TotalTime="{int(float(t.get("duration") or 0))}" Location="{esc(loc)}">')
        for cue in t.get("cues", []):
            ctype = "0"
            name = esc(cue.get("name") or "Cue")
            start = float(cue.get("time") or 0)
            lines.append(f'      <POSITION_MARK Name="{name}" Type="{ctype}" Start="{start:.3f}" Num="-1"/>')
        lines.append('    </TRACK>')
    lines.append('  </COLLECTION>')
    lines.append('  <PLAYLISTS>')
    lines.append('    <NODE Type="0" Name="ROOT" Count="1">')
    lines.append('      <NODE Name="DeckPrep Setlist" Type="1" KeyType="0" Entries="%d">' % len(items))
    for i, _ in enumerate(items, 1):
        lines.append(f'        <TRACK Key="{i}"/>')
    lines.append('      </NODE>')
    lines.append('    </NODE>')
    lines.append('  </PLAYLISTS>')
    lines.append('</DJ_PLAYLISTS>')
    return "\n".join(lines) + "\n"


def export_mixxx_csv(items: list[dict]) -> str:
    # Simple CSV that can be used as reference/import helper
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["#","Artist","Title","Album","BPM","Key","Duration","Location","Cue1_Name","Cue1_Time","Cue2_Name","Cue2_Time","Cue3_Name","Cue3_Time","Cue4_Name","Cue4_Time"])
    for i, it in enumerate(items, 1):
        t = it["track"]
        cues = t.get("cues", [])[:4]
        row = [i, t.get("artist") or "", t.get("title") or "", t.get("album") or "", t.get("bpm") or "", t.get("camelot") or t.get("musical_key") or "", _fmt_time(t.get("duration")), t.get("path") or ""]
        for c in cues:
            row += [c.get("name") or "Cue", _fmt_time(c.get("time"))]
        while len(row) < 16:
            row += ["", ""]
        w.writerow(row)
    return out.getvalue()


def export_generic_dj_csv(items: list[dict], target: str) -> str:
    # Generic cue sheet for Serato/VirtualDJ (manual import/reference) - safe, non-destructive
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow([f"# DeckPrep export for {target} (cue sheet - import/reference)"])
    w.writerow(["#","Artist","Title","BPM","Key","Camelot","Cue Name","Cue Time (s)","Cue Time (mm:ss)","Color","Source","File"])
    for i, it in enumerate(items, 1):
        t = it["track"]
        cues = t.get("cues", []) or [{"name": "(no cues)", "time": 0, "color": "", "source": ""}]
        for c in cues:
            tm = float(c.get("time") or 0)
            w.writerow([i, t.get("artist") or "", t.get("title") or "", t.get("bpm") or "", t.get("musical_key") or "", t.get("camelot") or "", c.get("name") or "", f"{tm:.2f}", _fmt_time(tm), c.get("color") or "", c.get("source") or "", t.get("path") or ""])
    return out.getvalue()


def export_pdf(setlist: dict, items: list[dict], transitions: list[dict], out_path: str) -> str:
    doc = SimpleDocTemplate(out_path, pagesize=landscape(A4), leftMargin=12*mm, rightMargin=12*mm, topMargin=10*mm, bottomMargin=10*mm)
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name='DPTitle', parent=styles['Title'], fontSize=22, leading=26, alignment=TA_CENTER, textColor=colors.HexColor('#121418'), spaceAfter=6))
    styles.add(ParagraphStyle(name='DPSub', parent=styles['Normal'], fontSize=10, leading=12, alignment=TA_CENTER, textColor=colors.HexColor('#444444'), spaceAfter=10))
    styles.add(ParagraphStyle(name='DPHead', parent=styles['Heading2'], fontSize=12, leading=14, textColor=colors.HexColor('#121418'), spaceBefore=4, spaceAfter=4))
    styles.add(ParagraphStyle(name='DPSmall', parent=styles['Normal'], fontSize=8, leading=10, textColor=colors.HexColor('#222222')))
    styles.add(ParagraphStyle(name='DPCell', parent=styles['Normal'], fontSize=7.5, leading=9))

    story = []
    story.append(Paragraph("DeckPrep – DJ Set Prep Sheet", styles['DPTitle']))
    total = sum(float(it['track'].get('duration') or 0) for it in items)
    story.append(Paragraph(f"Setlist: <b>{setlist.get('name','Untitled')}</b> &nbsp;|&nbsp; Tracks: {len(items)} &nbsp;|&nbsp; Total duration: {_fmt_time(total)} &nbsp;|&nbsp; Mode: {setlist.get('mode','auto')}", styles['DPSub']))

    # Track table
    story.append(Paragraph("Setlist & Cue Points", styles['DPHead']))
    data = [["#", "Artist / Title", "BPM", "Key", "Energy", "Dur", "Cue points (name @ time)"]]
    for i, it in enumerate(items, 1):
        t = it['track']
        cues = ", ".join([f"{c.get('name')} @ {_fmt_time(c.get('time'))}" for c in (t.get('cues') or [])])
        name = (t.get('artist') or '') + (' - ' if t.get('artist') else '') + (t.get('title') or t.get('filename') or '')
        energy = float(t.get('energy') or 0)
        energy_label = f"{energy:.2f}"
        data.append([str(i), Paragraph(esc_html(name), styles['DPCell']), str(t.get('bpm') or '-'), f"{t.get('camelot') or '-'} ({t.get('musical_key') or '-'})", energy_label, _fmt_time(t.get('duration')), Paragraph(esc_html(cues or '-'), styles['DPCell'])])
    table = Table(data, colWidths=[10*mm, 60*mm, 14*mm, 28*mm, 14*mm, 14*mm, 120*mm])
    table.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#1C2027')),
        ('TEXTCOLOR', (0,0), (-1,0), colors.white),
        ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
        ('FONTSIZE', (0,0), (-1,-1), 7.5),
        ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, colors.HexColor('#F4F7FA')]),
        ('GRID', (0,0), (-1,-1), 0.4, colors.HexColor('#BBBBBB')),
        ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ('PADDING', (0,0), (-1,-1), 3),
    ]))
    story.append(table)
    story.append(Spacer(1, 4*mm))

    # Transitions
    story.append(Paragraph("Transition Plan (what to do)", styles['DPHead']))
    if not transitions:
        story.append(Paragraph("No transitions (need at least 2 tracks).", styles['Normal']))
    for idx, tr in enumerate(transitions, 1):
        a = tr['from_track']; b = tr['to_track']
        header = f"{idx}. {a.get('artist') or ''} - {a.get('title') or 'Track A'}  →  {b.get('artist') or ''} - {b.get('title') or 'Track B'}"
        meta = f"Score: {tr['score']['label']} ({tr['score']['score']}) | Technique: {tr['technique']} | Mix out A: {_fmt_time(tr['points']['a_mix_out'])} | Mix in B: {_fmt_time(tr['points']['b_mix_in'])}"
        reason = " | ".join(tr['score'].get('reasons', []))
        steps = ListFlowable([ListItem(Paragraph(esc_html(f"{s['at']}: {s['action']} — {s['detail']}"), styles['DPCell']), leftIndent=8) for s in tr.get('steps', [])], bulletType='1', leftIndent=6)
        warns = tr.get('warnings') or []
        warn_para = Paragraph("<b>Warnings:</b> " + esc_html("; ".join(warns)), styles['DPCell']) if warns else Paragraph("<b>Warnings:</b> None", styles['DPCell'])
        block = [Paragraph(esc_html(header), styles['Normal']), Paragraph(esc_html(meta), styles['DPSmall']), Paragraph(esc_html(reason), styles['DPSmall']), Spacer(1,1*mm), steps, Spacer(1,1*mm), warn_para, Spacer(1,2*mm)]
        story.append(KeepTogether(block))

    story.append(Spacer(1, 2*mm))
    story.append(Paragraph("<i>Tip: follow the 8/16-bar phrase counts and do the bass swap (lower A bass, raise B bass) for clean blends.</i>", styles['DPSmall']))
    doc.build(story)
    return out_path


def esc_html(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
