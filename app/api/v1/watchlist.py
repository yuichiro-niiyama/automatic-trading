"""監視銘柄 API エンドポイント。"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.watchlist_item import WatchlistItem
from app.schemas.watchlist import WatchlistItemCreate, WatchlistItemResponse
from app.services.config.watchlist import WatchlistDuplicateSymbolError, WatchlistService

router = APIRouter(prefix="/watchlist")


@router.get(
    "/",
    response_model=list[WatchlistItemResponse],
    summary="監視銘柄一覧を取得",
)
def list_watchlist(db: Session = Depends(get_db)) -> list[WatchlistItem]:
    """監視銘柄一覧を取得する。"""
    return WatchlistService(db).list_all()


@router.post(
    "/",
    response_model=WatchlistItemResponse,
    status_code=status.HTTP_201_CREATED,
    summary="監視銘柄を追加",
)
def create_watchlist_item(body: WatchlistItemCreate, db: Session = Depends(get_db)) -> WatchlistItem:
    """監視銘柄を新規登録する。"""
    try:
        return WatchlistService(db).create(body)
    except WatchlistDuplicateSymbolError as exc:
        # 同一銘柄の重複登録は 409 で返す。
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@router.delete(
    "/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="監視銘柄を削除",
)
def delete_watchlist_item(item_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    """監視銘柄を削除する。"""
    # 対象 ID が存在しない場合は 404。
    if not WatchlistService(db).delete(item_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
