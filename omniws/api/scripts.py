"""HTTP API for zero-token project script discovery, saved commands, and deterministic execution."""

from __future__ import annotations

import uuid
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .. import app_settings, scripts_runner, shared_log
from ..engine.harness import VERIFY_CONTRACTS_KEY, VerifyContract, suggest_verify_contract
from ..files import FileError, ProjectFiles

router = APIRouter()


def db(request: Request):
    yield from request.app.state.get_session()


class RunScriptBody(BaseModel):
    command: str = Field(min_length=1, max_length=2000)
    label: str | None = Field(default=None, max_length=120)
    timeout: int = Field(default=60, ge=5, le=300)


class SaveScriptBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    command: str = Field(min_length=1, max_length=2000)
    project: str | None = Field(default=None, max_length=200)


class VerifyContractBody(BaseModel):
    command: str | None = Field(default=None, max_length=2000)
    timeout: int = Field(default=scripts_runner.DEFAULT_TIMEOUT, ge=5, le=scripts_runner.MAX_TIMEOUT)
    rubric_path: str | None = Field(default=None, max_length=400)


@router.get("/api/projects/{name:path}/scripts")
async def list_project_scripts(name: str, request: Request, session: Session = Depends(db)):
    state = request.app.state
    try:
        discovered = await run_in_threadpool(scripts_runner.discover, state.settings, name)
    except FileError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc
    saved = app_settings.read(session, scripts_runner.SAVED_SCRIPTS_KEY, [])
    relevant_saved = [item for item in saved if not item.get("project") or item.get("project") == name]
    return {
        "enabled": state.settings.omni_allow_terminal,
        "discovered": discovered,
        "saved": relevant_saved,
    }


@router.post("/api/projects/{name:path}/scripts/run")
async def run_project_script(name: str, body: RunScriptBody, request: Request):
    state = request.app.state
    try:
        result = await scripts_runner.execute(state.settings, name, body.command, body.timeout)
    except scripts_runner.ScriptError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc
    title = (body.label or body.command).strip()[:160]
    summary = (
        f"成功 ({result['duration']}s)"
        if result["ok"]
        else f"失敗 (exit {result['exit_code']}, {result['duration']}s): {(result['error_excerpt'] or '')[:240]}"
    )
    await run_in_threadpool(
        shared_log.append,
        state.settings.omni_data_dir,
        kind="script",
        project=name,
        source="script",
        title=title,
        summary=summary,
        meta={"command": body.command, "exit_code": result["exit_code"], "duration": result["duration"]},
    )
    return result


@router.get("/api/scripts/saved")
def list_saved_scripts(session: Session = Depends(db)):
    return {"saved": app_settings.read(session, scripts_runner.SAVED_SCRIPTS_KEY, [])}


@router.post("/api/scripts/saved", status_code=201)
def save_script(body: SaveScriptBody, session: Session = Depends(db)):
    saved = list(app_settings.read(session, scripts_runner.SAVED_SCRIPTS_KEY, []))
    if len(saved) >= 60:
        raise HTTPException(status_code=400, detail="保存できるコマンドは60件までです")
    entry = {"id": str(uuid.uuid4()), "name": body.name.strip(), "command": body.command.strip(),
             "project": body.project.strip() if body.project else None}
    saved.append(entry)
    app_settings.write(session, scripts_runner.SAVED_SCRIPTS_KEY, saved)
    session.commit()
    return entry


@router.delete("/api/scripts/saved/{script_id}")
def delete_saved_script(script_id: str, session: Session = Depends(db)):
    saved = [item for item in app_settings.read(session, scripts_runner.SAVED_SCRIPTS_KEY, []) if item.get("id") != script_id]
    app_settings.write(session, scripts_runner.SAVED_SCRIPTS_KEY, saved)
    session.commit()
    return {"ok": True}


@router.get("/api/projects/{name:path}/verify-contract")
async def get_verify_contract(name: str, request: Request, session: Session = Depends(db)):
    state = request.app.state
    try:
        files = await run_in_threadpool(ProjectFiles, state.settings, name)
        suggested = await run_in_threadpool(suggest_verify_contract, files.root)
    except FileError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc
    contracts = app_settings.read(session, VERIFY_CONTRACTS_KEY, {})
    saved = contracts.get(name) if isinstance(contracts, dict) else None
    return {
        "enabled": state.settings.omni_allow_terminal,
        "contract": saved,
        "suggested": suggested.to_dict() if suggested else None,
    }


@router.put("/api/projects/{name:path}/verify-contract")
async def put_verify_contract(name: str, body: VerifyContractBody, request: Request, session: Session = Depends(db)):
    state = request.app.state
    try:
        await run_in_threadpool(ProjectFiles, state.settings, name)
    except FileError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc
    contracts = dict(app_settings.read(session, VERIFY_CONTRACTS_KEY, {}) or {})
    cmd = (body.command or "").strip()
    if not cmd:
        contracts.pop(name, None)
        app_settings.write(session, VERIFY_CONTRACTS_KEY, contracts)
        session.commit()
        return {"contract": None}
    blocked = scripts_runner._denied(cmd, state.settings.shell_deny())
    if blocked:
        raise HTTPException(status_code=403, detail=f"拒否リストに含まれるコマンドは設定できません: {blocked}")
    contract = VerifyContract(command=cmd, timeout=body.timeout, rubric_path=body.rubric_path).to_dict()
    contracts[name] = contract
    app_settings.write(session, VERIFY_CONTRACTS_KEY, contracts)
    session.commit()
    return {"contract": contract}
