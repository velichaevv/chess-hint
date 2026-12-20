import os
import asyncio
from contextlib import asynccontextmanager
from typing import Optional

import chess
import chess.engine
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

STOCKFISH_PATH = os.environ.get("STOCKFISH_PATH", "/usr/games/stockfish")
STOCKFISH_DEPTH = int(os.environ.get("STOCKFISH_DEPTH", "20"))
STOCKFISH_MOVETIME_MS = int(os.environ.get("STOCKFISH_MOVETIME_MS", "1500"))
STOCKFISH_THREADS = int(os.environ.get("STOCKFISH_THREADS", "1"))
STOCKFISH_HASH_MB = int(os.environ.get("STOCKFISH_HASH_MB", "128"))

_engine: Optional[chess.engine.SimpleEngine] = None
_engine_lock = asyncio.Lock()


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _engine
    try:
        _engine = chess.engine.SimpleEngine.popen_uci(STOCKFISH_PATH)
        _engine.configure({
            "Threads": STOCKFISH_THREADS,
            "Hash": STOCKFISH_HASH_MB,
        })
        print(f"[startup] Stockfish loaded from {STOCKFISH_PATH}")
    except Exception as e:
        print(f"[startup] Stockfish not available: {e}")
        _engine = None
    yield
    if _engine is not None:
        try:
            _engine.quit()
        except Exception:
            pass


app = FastAPI(title="ChessHint API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class BestMoveRequest(BaseModel):
    fen: str = Field(..., description="FEN позиции")
    movetime_ms: Optional[int] = Field(None, ge=100, le=10000)
    depth: Optional[int] = Field(None, ge=1, le=30)
    skill: Optional[int] = Field(None, ge=0, le=20)


class BestMoveResponse(BaseModel):
    best_move_uci: str
    best_move_san: str
    eval_cp: Optional[int] = None
    eval_mate: Optional[int] = None
    pv: list[str] = []
    depth: int
    seldepth: Optional[int] = None
    nodes: Optional[int] = None
    time_ms: Optional[int] = None


def _score_to_eval(score: chess.engine.PovScore) -> tuple[Optional[int], Optional[int]]:
    """Возвращает (cp, mate) с точки зрения стороны, чей ход."""
    if score.is_mate():
        return None, score.mate()
    cp = score.score()
    return cp, None


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "engine": _engine is not None,
        "engine_path": STOCKFISH_PATH,
        "depth": STOCKFISH_DEPTH,
        "movetime_ms": STOCKFISH_MOVETIME_MS,
    }


@app.post("/best-move", response_model=BestMoveResponse)
async def best_move(req: BestMoveRequest):
    if _engine is None:
        raise HTTPException(status_code=503, detail="Stockfish не запущен на сервере")

    try:
        board = chess.Board(req.fen)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Невалидный FEN: {e}")

    if board.is_game_over():
        raise HTTPException(status_code=400, detail="Игра окончена (мат/пат/ничья)")

    movetime_ms = req.movetime_ms or STOCKFISH_MOVETIME_MS
    depth = req.depth or STOCKFISH_DEPTH
    skill = req.skill

    async with _engine_lock:
        try:
            limit = chess.engine.Limit(time=movetime_ms / 1000.0, depth=depth)
            if skill is not None:
                _engine.configure({"Skill Level": skill})

            with await asyncio.to_thread(
                _engine.analyse, board, limit
            ) as info:
                pass  # not needed, sync call below

            info = await asyncio.to_thread(_engine.analyse, board, limit)

            best = info.get("pv", [None])[0]
            if best is None:
                raise HTTPException(status_code=500, detail="Движок не вернул ход")

            pv_moves = info.get("pv", [])[:8]
            pv_san: list[str] = []
            tmp = board.copy()
            for m in pv_moves:
                try:
                    pv_san.append(tmp.san(m))
                    tmp.push(m)
                except Exception:
                    break

            score = info.get("score")
            cp = mate = None
            if score is not None:
                pov = score.pov(board.turn)
                if pov.is_mate():
                    mate = pov.mate()
                else:
                    cp = pov.score()

            return BestMoveResponse(
                best_move_uci=best.uci(),
                best_move_san=board.san(best),
                eval_cp=cp,
                eval_mate=mate,
                pv=pv_san,
                depth=info.get("depth", 0),
                seldepth=info.get("seldepth"),
                nodes=info.get("nodes"),
                time_ms=int((info.get("time") or 0) * 1000),
            )
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Ошибка движка: {e}")


@app.get("/")
async def index():
    return FileResponse("static/index.html")


app.mount("/static", StaticFiles(directory="static"), name="static")