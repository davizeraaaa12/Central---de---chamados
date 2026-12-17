# Central de chamados

Fila simples para registrar solicitações, priorizar atendimento e acompanhar prazo.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn app:app --reload
```

Abra `http://127.0.0.1:8000`; a API está em `/docs`. O prazo de demonstração varia conforme a prioridade.
