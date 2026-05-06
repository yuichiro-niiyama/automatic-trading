import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.watchlist_item import WatchlistItem
from app.repositories.watchlist_repository import WatchlistRepository
from app.schemas.watchlist import WatchlistItemCreate, WatchlistItemResponse, WatchlistItemUpdate
from app.services.cache_service import setting_cache

router = APIRouter(prefix="/watchlist")


@router.get(
    "/",
    response_model=list[WatchlistItemResponse],
    summary="監視銘柄一覧を取得",
    description="登録されている監視銘柄の一覧を返します。`enabled_only=true` で有効な銘柄のみに絞り込みます。",
)
def list_watchlist(
    enabled_only: Annotated[
        bool,
        Query(description="有効な銘柄のみ返す場合は true。", examples=[False]),
    ] = False,
    db: Session = Depends(get_db),
) -> list[WatchlistItem]:
    """監視銘柄一覧を取得する。"""
    repo = WatchlistRepository(db)
    if enabled_only:
        return repo.get_enabled()
    return repo.get_all()


@router.post(
    "/",
    response_model=WatchlistItemResponse,
    status_code=status.HTTP_201_CREATED,
    summary="監視銘柄を追加",
    description="新しい銘柄を監視リストに追加します。同一シンボルは重複登録できません。",
)
def create_watchlist_item(
    body: WatchlistItemCreate,
    db: Session = Depends(get_db),
) -> WatchlistItem:
    """監視銘柄を新規登録する。シンボル重複時は 409。"""
    repo = WatchlistRepository(db)
    if repo.get_by_symbol(body.symbol):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Symbol already exists: {body.symbol}",
        )
    item = WatchlistItem(
        symbol=body.symbol,
        name=body.name,
        market=body.market,
        enabled=body.enabled,
    )
    item = repo.create(item)
    setting_cache.invalidate("watchlist_enabled")
    return item


@router.patch(
    "/{item_id}",
    response_model=WatchlistItemResponse,
    summary="監視銘柄の有効/無効を更新",
    description="指定した監視銘柄の `enabled` フラグを更新します。",
)
def update_watchlist_item(
    item_id: uuid.UUID,
    body: WatchlistItemUpdate,
    db: Session = Depends(get_db),
) -> WatchlistItem:
    """監視銘柄の有効/無効を切り替える。"""
    repo = WatchlistRepository(db)
    item = repo.get_by_id(item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    if body.enabled is not None:
        item.enabled = body.enabled
    item = repo.update(item)
    setting_cache.invalidate("watchlist_enabled")
    return item


@router.delete(
    "/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="監視銘柄を削除",
    description="指定した監視銘柄を監視リストから削除します。",
)
def delete_watchlist_item(
    item_id: uuid.UUID,
    db: Session = Depends(get_db),
) -> None:
    """監視銘柄を削除する。"""
    repo = WatchlistRepository(db)
    item = repo.get_by_id(item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    repo.delete(item)
    setting_cache.invalidate("watchlist_enabled")
