import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.strategy_set import StrategySet, StrategySetStrategy, StrategySetSymbol
from app.repositories.strategy_set_repository import (
    StrategySetRepository,
    StrategySetStrategyRepository,
    StrategySetSymbolRepository,
)
from app.schemas.strategy_set import (
    StrategySetCreate,
    StrategySetDetailResponse,
    StrategySetResponse,
    StrategySetStrategyCreate,
    StrategySetStrategyResponse,
    StrategySetStrategyUpdate,
    StrategySetSymbolCreate,
    StrategySetSymbolResponse,
    StrategySetUpdate,
)
from app.services.cache_service import setting_cache

router = APIRouter(prefix="/strategy-sets")


def _invalidate() -> None:
    setting_cache.invalidate("active_strategy_set")


# ---------------------------------------------------------------------------
# StrategySet CRUD
# ---------------------------------------------------------------------------


@router.get(
    "/",
    response_model=list[StrategySetResponse],
    summary="戦略セット一覧を取得",
)
def list_strategy_sets(db: Session = Depends(get_db)) -> list[dict]:
    sets = StrategySetRepository(db).get_all()
    return [
        {
            "id": s.id, "name": s.name, "description": s.description,
            "enabled": s.enabled, "created_at": s.created_at, "updated_at": s.updated_at,
            "strategy_count": len(s.strategies) if s.strategies else 0,
            "symbol_count": len(s.symbols) if s.symbols else 0,
        }
        for s in sets
    ]


@router.post(
    "/",
    response_model=StrategySetResponse,
    status_code=status.HTTP_201_CREATED,
    summary="戦略セットを作成",
)
def create_strategy_set(body: StrategySetCreate, db: Session = Depends(get_db)) -> dict:
    repo = StrategySetRepository(db)
    s = StrategySet(name=body.name, description=body.description, enabled=False)
    s = repo.create(s)
    if body.enabled:
        s = repo.activate(s.id)
    _invalidate()
    return {
        "id": s.id, "name": s.name, "description": s.description,
        "enabled": s.enabled, "created_at": s.created_at, "updated_at": s.updated_at,
        "strategy_count": 0, "symbol_count": 0,
    }


@router.get("/{set_id}", response_model=StrategySetDetailResponse, summary="戦略セット詳細を取得")
def get_strategy_set(set_id: uuid.UUID, db: Session = Depends(get_db)) -> dict:
    s = StrategySetRepository(db).get_detail(set_id)
    if s is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return {
        "id": s.id, "name": s.name, "description": s.description,
        "enabled": s.enabled, "created_at": s.created_at, "updated_at": s.updated_at,
        "strategies": [_build_strategy_response(it) for it in (s.strategies or [])],
        "symbols": [_build_symbol_response(it) for it in (s.symbols or [])],
    }


@router.patch("/{set_id}", response_model=StrategySetResponse, summary="戦略セットを更新")
def update_strategy_set(set_id: uuid.UUID, body: StrategySetUpdate, db: Session = Depends(get_db)) -> dict:
    repo = StrategySetRepository(db)
    s = repo.get_by_id(set_id)
    if s is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    if body.name is not None:
        s.name = body.name
    if body.description is not None:
        s.description = body.description
    if body.enabled is not None:
        s.enabled = body.enabled
    s = repo.update(s)
    if body.enabled:
        s = repo.activate(set_id)
    _invalidate()
    return {
        "id": s.id, "name": s.name, "description": s.description,
        "enabled": s.enabled, "created_at": s.created_at, "updated_at": s.updated_at,
        "strategy_count": 0, "symbol_count": 0,
    }


@router.delete("/{set_id}", status_code=status.HTTP_204_NO_CONTENT, summary="戦略セットを削除")
def delete_strategy_set(set_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    repo = StrategySetRepository(db)
    s = repo.get_by_id(set_id)
    if s is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    repo.delete(s)
    _invalidate()


@router.post("/{set_id}/activate", response_model=StrategySetResponse, summary="戦略セットを有効化")
def activate_strategy_set(set_id: uuid.UUID, db: Session = Depends(get_db)) -> dict:
    try:
        s = StrategySetRepository(db).activate(set_id)
        _invalidate()
        return {
            "id": s.id, "name": s.name, "description": s.description,
            "enabled": s.enabled, "created_at": s.created_at, "updated_at": s.updated_at,
            "strategy_count": 0, "symbol_count": 0,
        }
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)


# ---------------------------------------------------------------------------
# StrategySetStrategy
# ---------------------------------------------------------------------------


def _build_strategy_response(item: StrategySetStrategy) -> dict:
    cfg = item.strategy_config
    return {
        "id": item.id, "strategy_set_id": item.strategy_set_id,
        "strategy_config_id": item.strategy_config_id, "enabled": item.enabled,
        "strategy_name": cfg.name if cfg else "",
        "strategy_type": cfg.strategy_type if cfg else "",
    }


@router.get("/{set_id}/strategies", response_model=list[StrategySetStrategyResponse], summary="セット内の戦略一覧")
def list_set_strategies(set_id: uuid.UUID, db: Session = Depends(get_db)) -> list[dict]:
    items = StrategySetStrategyRepository(db).get_by_set(set_id)
    return [_build_strategy_response(item) for item in items]


@router.post(
    "/{set_id}/strategies",
    response_model=StrategySetStrategyResponse,
    status_code=status.HTTP_201_CREATED,
    summary="セットに戦略を紐づけ",
    description="登録済み StrategyConfig のIDを指定してセットに追加します。",
)
def add_strategy_to_set(set_id: uuid.UUID, body: StrategySetStrategyCreate, db: Session = Depends(get_db)) -> dict:
    if StrategySetRepository(db).get_by_id(set_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="セットが見つかりません")
    item = StrategySetStrategy(strategy_set_id=set_id, strategy_config_id=body.strategy_config_id)
    item = StrategySetStrategyRepository(db).create(item)
    _invalidate()
    return _build_strategy_response(item)


@router.patch("/{set_id}/strategies/{item_id}", response_model=StrategySetStrategyResponse, summary="セット内の戦略を更新")
def update_set_strategy(set_id: uuid.UUID, item_id: uuid.UUID, body: StrategySetStrategyUpdate, db: Session = Depends(get_db)) -> dict:
    repo = StrategySetStrategyRepository(db)
    item = repo.get_by_id(item_id)
    if item is None or str(item.strategy_set_id) != str(set_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    if body.enabled is not None:
        item.enabled = body.enabled
    item = repo.update(item)
    _invalidate()
    return _build_strategy_response(item)


@router.delete("/{set_id}/strategies/{item_id}", status_code=status.HTTP_204_NO_CONTENT, summary="セットから戦略を外す")
def remove_strategy_from_set(set_id: uuid.UUID, item_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    repo = StrategySetStrategyRepository(db)
    item = repo.get_by_id(item_id)
    if item is None or str(item.strategy_set_id) != str(set_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    repo.delete(item)
    _invalidate()


# ---------------------------------------------------------------------------
# StrategySetSymbol
# ---------------------------------------------------------------------------


def _build_symbol_response(item: StrategySetSymbol) -> dict:
    w = item.watchlist_item
    return {
        "id": item.id, "strategy_set_id": item.strategy_set_id,
        "watchlist_item_id": item.watchlist_item_id, "enabled": item.enabled,
        "symbol": w.symbol if w else "",
        "name": w.name if w else "",
        "market": w.market if w else "US",
    }


@router.get("/{set_id}/symbols", response_model=list[StrategySetSymbolResponse], summary="セット内の監視銘柄一覧")
def list_set_symbols(set_id: uuid.UUID, db: Session = Depends(get_db)) -> list[dict]:
    items = StrategySetSymbolRepository(db).get_by_set(set_id)
    return [_build_symbol_response(item) for item in items]


@router.post(
    "/{set_id}/symbols",
    response_model=StrategySetSymbolResponse,
    status_code=status.HTTP_201_CREATED,
    summary="セットに監視銘柄を紐づけ",
    description="登録済み WatchlistItem のIDを指定してセットに追加します。",
)
def add_symbol_to_set(set_id: uuid.UUID, body: StrategySetSymbolCreate, db: Session = Depends(get_db)) -> dict:
    if StrategySetRepository(db).get_by_id(set_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="セットが見つかりません")
    item = StrategySetSymbol(strategy_set_id=set_id, watchlist_item_id=body.watchlist_item_id)
    item = StrategySetSymbolRepository(db).create(item)
    _invalidate()
    db.refresh(item)
    return _build_symbol_response(item)


@router.delete("/{set_id}/symbols/{item_id}", status_code=status.HTTP_204_NO_CONTENT, summary="セットから監視銘柄を外す")
def remove_symbol_from_set(set_id: uuid.UUID, item_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    repo = StrategySetSymbolRepository(db)
    item = repo.get_by_id(item_id)
    if item is None or str(item.strategy_set_id) != str(set_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    repo.delete(item)
    _invalidate()
