import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.watchlist_item import WatchlistItem
from app.repositories.watchlist_repository import WatchlistRepository
from app.schemas.watchlist import WatchlistItemCreate, WatchlistItemResponse
from app.services.cache_service import setting_cache

router = APIRouter(prefix="/watchlist")


@router.get(
    "/",
    response_model=list[WatchlistItemResponse],
    summary="監視銘柄一覧を取得",
)
def list_watchlist(db: Session = Depends(get_db)) -> list[WatchlistItem]:
    return WatchlistRepository(db).get_all()


@router.post(
    "/",
    response_model=WatchlistItemResponse,
    status_code=status.HTTP_201_CREATED,
    summary="監視銘柄を追加",
)
def create_watchlist_item(body: WatchlistItemCreate, db: Session = Depends(get_db)) -> WatchlistItem:
    repo = WatchlistRepository(db)
    if repo.get_by_symbol(body.symbol):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Symbol already exists: {body.symbol}")
    item = WatchlistItem(symbol=body.symbol, name=body.name, market=body.market)
    item = repo.create(item)
    setting_cache.invalidate("watchlist_all")
    return item


@router.delete(
    "/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="監視銘柄を削除",
)
def delete_watchlist_item(item_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    repo = WatchlistRepository(db)
    item = repo.get_by_id(item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    repo.delete(item)
    setting_cache.invalidate("watchlist_all")
