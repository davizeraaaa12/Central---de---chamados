from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
from typing import Iterator, Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

DB_PATH = Path(__file__).with_name("chamados.db")
SLA_HOURS = {"high": 4, "medium": 24, "low": 72}


@contextmanager
def db() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def initialize() -> None:
    with db() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS tickets (
            id INTEGER PRIMARY KEY,
            subject TEXT NOT NULL,
            requester TEXT NOT NULL,
            description TEXT NOT NULL,
            priority TEXT NOT NULL CHECK(priority IN ('low','medium','high')),
            assigned_to TEXT,
            status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','in_progress','resolved')),
            created_at TEXT NOT NULL,
            due_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tickets_status_due ON tickets(status, due_at)")


@asynccontextmanager
async def lifespan(_: FastAPI):
    initialize()
    yield


app = FastAPI(title="Central de Chamados", version="0.1.0", lifespan=lifespan)


class TicketInput(BaseModel):
    subject: str = Field(min_length=4, max_length=140)
    requester: str = Field(min_length=2, max_length=100)
    description: str = Field(min_length=8, max_length=2000)
    priority: Literal["low", "medium", "high"] = "medium"
    assigned_to: str | None = Field(default=None, max_length=100)


class StatusInput(BaseModel):
    status: Literal["open", "in_progress", "resolved"]


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def home():
    return PAGE


@app.get("/api/tickets")
def tickets():
    with db() as conn:
        rows = conn.execute("SELECT * FROM tickets ORDER BY CASE priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, created_at DESC").fetchall()
    return [dict(row) for row in rows]


@app.get("/api/summary")
def summary():
    with db() as conn:
        row = conn.execute("""
            SELECT COUNT(*) AS total,
              SUM(CASE WHEN status='open' THEN 1 ELSE 0 END) AS open,
              SUM(CASE WHEN status='in_progress' THEN 1 ELSE 0 END) AS in_progress,
              SUM(CASE WHEN status!='resolved' AND due_at < ? THEN 1 ELSE 0 END) AS overdue
            FROM tickets
        """, (datetime.now(timezone.utc).isoformat(),)).fetchone()
    return {key: row[key] or 0 for key in ("total", "open", "in_progress", "overdue")}


@app.post("/api/tickets", status_code=201)
def create_ticket(payload: TicketInput):
    now = datetime.now(timezone.utc)
    due = now + timedelta(hours=SLA_HOURS[payload.priority])
    with db() as conn:
        cursor = conn.execute(
            "INSERT INTO tickets(subject,requester,description,priority,assigned_to,created_at,due_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
            (payload.subject.strip(), payload.requester.strip(), payload.description.strip(), payload.priority, payload.assigned_to, now.isoformat(), due.isoformat(), now.isoformat()),
        )
        row = conn.execute("SELECT * FROM tickets WHERE id=?", (cursor.lastrowid,)).fetchone()
    return dict(row)


@app.patch("/api/tickets/{ticket_id}/status")
def update_ticket(ticket_id: int, payload: StatusInput):
    with db() as conn:
        cursor = conn.execute("UPDATE tickets SET status=?, updated_at=? WHERE id=?", (payload.status, datetime.now(timezone.utc).isoformat(), ticket_id))
        if cursor.rowcount == 0:
            raise HTTPException(404, "Chamado não encontrado.")
        row = conn.execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()
    return dict(row)


PAGE = """<!doctype html><html lang='pt-BR'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>Central de Chamados</title>
<style>body{font:15px system-ui;margin:0;background:#f3f6fa;color:#20314a}main{max-width:1050px;margin:40px auto;padding:0 18px}.muted{color:#718096}.cards{display:flex;gap:12px;margin:22px 0}.card,section{flex:1;background:white;border:1px solid #e2e8f0;border-radius:10px;padding:16px}.value{font-size:24px;font-weight:700}form{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0}input,textarea,select,button{padding:9px;border:1px solid #d9e0e9;border-radius:6px;background:white}textarea{min-width:220px}button{cursor:pointer;background:#4569df;color:white}table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:10px 7px;border-bottom:1px solid #edf0f4;font-size:12px}.high{color:#be4949;font-weight:bold}.medium{color:#aa741b}.low{color:#4a8a71}@media(max-width:700px){.cards{flex-wrap:wrap}.card{min-width:40%}}</style>
<main><h1>Central de chamados</h1><p class='muted'>Priorize solicitações e acompanhe prazos de atendimento.</p><div class='cards'><div class='card'>Total<div class='value' id='total'>—</div></div><div class='card'>Abertos<div class='value' id='open'>—</div></div><div class='card'>Em atendimento<div class='value' id='progress'>—</div></div><div class='card'>Atrasados<div class='value' id='overdue'>—</div></div></div><section><h2>Abrir chamado</h2><form id='form'><input name='subject' placeholder='Assunto' required><input name='requester' placeholder='Solicitante' required><select name='priority'><option value='low'>Baixa</option><option value='medium' selected>Média</option><option value='high'>Alta</option></select><input name='assigned_to' placeholder='Responsável (opcional)'><textarea name='description' placeholder='Descreva a solicitação' required></textarea><button>Abrir</button></form><table><thead><tr><th>Chamado</th><th>Solicitante</th><th>Prioridade</th><th>Responsável</th><th>Prazo</th><th>Status</th><th>Ação</th></tr></thead><tbody id='rows'></tbody></table></section></main>
<script>const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));const sl={open:'Aberto',in_progress:'Em atendimento',resolved:'Resolvido'};async function api(u,o){let r=await fetch(u,{...o,headers:{'Content-Type':'application/json',...(o?.headers||{})}}),d=await r.json();if(!r.ok)throw Error(d.detail||'Erro');return d}async function load(){let [a,s]=await Promise.all([api('/api/tickets'),api('/api/summary')]);total.textContent=s.total;open.textContent=s.open;progress.textContent=s.in_progress;overdue.textContent=s.overdue;rows.innerHTML=a.map(x=>`<tr><td><b>#${x.id} ${esc(x.subject)}</b><br>${esc(x.description)}</td><td>${esc(x.requester)}</td><td class='${x.priority}'>${x.priority}</td><td>${esc(x.assigned_to||'—')}</td><td>${new Date(x.due_at).toLocaleString('pt-BR')}</td><td>${sl[x.status]}</td><td>${x.status==='resolved'?'—':`<select onchange='setStatus(${x.id},this.value)'><option value='open' ${x.status==='open'?'selected':''}>Aberto</option><option value='in_progress' ${x.status==='in_progress'?'selected':''}>Em atendimento</option><option value='resolved'>Resolver</option></select>`}</td></tr>`).join('')}async function setStatus(id,status){try{await api('/api/tickets/'+id+'/status',{method:'PATCH',body:JSON.stringify({status})});load()}catch(e){alert(e.message)}}document.querySelector('#form').onsubmit=async e=>{e.preventDefault();let f=new FormData(e.target);try{await api('/api/tickets',{method:'POST',body:JSON.stringify({subject:f.get('subject'),requester:f.get('requester'),description:f.get('description'),priority:f.get('priority'),assigned_to:f.get('assigned_to')||null})});e.target.reset();load()}catch(err){alert(err.message)}};load();</script></html>"""
