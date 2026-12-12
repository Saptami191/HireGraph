"""Shared visual elements for the Streamlit workspace."""

from html import escape

import streamlit as st

STYLE = """
<style>
:root {color-scheme:light}
.stApp {font-family:Inter,system-ui,sans-serif;color:#102C36}
[data-testid="stHeader"] {background:#F6F8FA}
[data-testid="stMainBlockContainer"] {max-width:1320px;padding-top:3.25rem;padding-bottom:4rem}
[data-testid="stSidebar"] {border-right:1px solid #DFE8EA}
[data-testid="stSidebar"] [role="radiogroup"] {gap:.38rem}
.st-key-research_panel,.st-key-guidance_panel {background:#fff;border-radius:14px}
.at-logo {width:40px;height:40px;flex:0 0 40px;background:#0F766E;border-radius:10px;position:relative}
.at-logo::before,.at-logo::after,.at-logo i {content:"";position:absolute;box-sizing:border-box;display:block}
.at-logo::before {width:22px;height:22px;border:1.4px solid #E5FAF7;border-radius:50%;left:9px;top:9px}
.at-logo::after {width:11px;height:22px;border:1.3px solid #E5FAF7;border-radius:50%;left:14.5px;top:9px}
.at-logo i {width:21px;border-top:1px solid #E5FAF7;left:9.5px;top:19.5px}
.at-brand {display:flex;align-items:center;gap:11px;margin:9px 0 26px}
.at-brand strong {display:block;font-size:1.05rem;letter-spacing:-.022em;color:#102C36}
.at-brand small {display:block;color:#56697A;font-size:.73rem}
.at-hero {background:#102C36;border:1px solid #1A3944;border-radius:16px;padding:29px 32px;
  color:#E9F4F5;margin-bottom:1.1rem}
.at-hero h1 {color:#FFF;margin:7px 0 8px;padding:0;font-size:clamp(1.7rem,4vw,2.55rem);
  line-height:1.13;font-weight:720;letter-spacing:-.044em}
.at-hero p {max-width:690px;margin:0;color:#CCDFE2;font-size:.98rem;line-height:1.55}
.at-kicker {font-size:.71rem;font-weight:740;letter-spacing:.09em;text-transform:uppercase;color:#0F766E}
.at-hero .at-kicker {color:#9FE0D5}
.at-heading h1 {padding:0;margin:3px 0 5px;letter-spacing:-.04em}
.at-heading p {margin:0 0 12px;color:#54697B}
.at-caption {color:#54697B;font-size:.84rem}
.at-table {overflow:auto;background:white;border:1px solid #DFE8EA;border-radius:10px}
.at-table table {border-collapse:collapse;width:100%;font-size:.84rem;color:#102C36}
.at-table th {background:#EDF5F3;text-align:left;white-space:nowrap;font-weight:700}
.at-table td,.at-table th {padding:9px 12px;border-bottom:1px solid #E5ECEE}
.at-table tr:last-child td {border-bottom:0}
.at-table a {color:#0F766E;font-weight:650;white-space:nowrap}
.at-step {display:flex;gap:12px;padding:13px 0;border-top:1px solid #E5ECEE}
.at-step:first-child {border-top:0}
.at-step b {display:block;color:#102C36;font-size:.9rem}
.at-step span {display:block;color:#54697B;font-size:.82rem;line-height:1.45}
.at-step i {font-style:normal;color:#0F766E;background:#E6F4F1;
  min-width:27px;height:27px;border-radius:7px;text-align:center;line-height:27px;font-weight:700;font-size:.75rem}
.at-state {display:inline-block;border:1px solid #CDE5DE;background:#E9F5F1;color:#165E51;
  border-radius:99px;padding:4px 9px;font-size:.73rem;font-weight:680}
.at-state.demo {background:#FFF3DC;border-color:#F0D7A4;color:#794614}
.at-metric {min-height:106px;background:white;border:1px solid #DFE8EA;border-radius:12px;padding:13px 14px}
.at-metric span {display:block;font-size:.77rem;font-weight:650;color:#526879}
.at-metric strong {display:block;font-size:clamp(1rem,2.5vw,1.65rem);line-height:1.15;
  letter-spacing:-.035em;margin:.45rem 0 .3rem;color:#102C36;overflow-wrap:anywhere}
.at-metric small {font-size:.72rem;color:#54697B;display:block}
@media(max-width:760px) {
  [data-testid="stMainBlockContainer"] {padding-top:2.5rem}
  .at-hero {padding:20px}
  .at-metric {min-height:88px}
}
</style>
"""


def brand():
    st.html(
        '<div class="at-brand"><div class="at-logo" aria-hidden="true"><i></i></div><div><strong>TalentAtlas AI</strong>'
        "<small>Agentic Talent Market Intelligence</small></div></div>"
    )


def hero():
    st.html(
        '<div class="at-hero"><div class="at-kicker">Talent research workspace</div>'
        "<h1>Navigate the market. Hire with confidence.</h1>"
        "<p>Turn a hiring request into a market brief with posting data, compensation signals "
        "and traceable evidence.</p></div>"
    )


def heading(title, caption=""):
    st.html(
        f'<div class="at-heading"><h1>{escape(title)}</h1><p>{escape(caption)}</p></div>'
    )


def badge(label, *, demo=False):
    style = " demo" if demo else ""
    st.html(f'<span class="at-state{style}">{escape(label)}</span>')


def metric(label, value, hint):
    st.html(
        f'<div class="at-metric"><span>{escape(label)}</span>'
        f"<strong>{escape(str(value))}</strong><small>{escape(hint)}</small></div>"
    )


def data_table(rows, label):
    if not rows:
        return
    headers = "".join(f'<th scope="col">{escape(key)}</th>' for key in rows[0])
    body = []
    for row in rows:
        cells = []
        for key, value in row.items():
            text = escape(str(value)) if value is not None else "—"
            if key == "Source" and value and value.startswith(("http://", "https://")):
                text = f'<a href="{escape(value, quote=True)}" target="_blank" rel="noopener noreferrer">Open original</a>'
            cells.append(f"<td>{text}</td>")
        body.append("<tr>" + "".join(cells) + "</tr>")
    st.html(
        f'<div class="at-table" tabindex="0"><table aria-label="{escape(label, quote=True)}">'
        f"<thead><tr>{headers}</tr></thead><tbody>{''.join(body)}</tbody></table></div>"
    )


def steps():
    rows = (
        ("Define your search", "Enter a role, location and any seniority constraints."),
        (
            "Review the plan",
            "Clarify missing details or approve the search before retrieval.",
        ),
        (
            "Explore the evidence",
            "Compare skills, compensation and recent hiring activity.",
        ),
    )
    st.html(
        "".join(
            f'<div class="at-step"><i>{index:02}</i><div><b>{title}</b><span>{detail}</span></div></div>'
            for index, (title, detail) in enumerate(rows, start=1)
        )
    )
