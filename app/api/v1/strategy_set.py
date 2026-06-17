"""戦略セット API エンドポイント。"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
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
from app.services.config.strategy_set import StrategySetNotFoundError, StrategySetService

router = APIRouter(prefix="/strategy-sets")


@router.get(
    "/",
    response_model=list[StrategySetResponse],
    summary="戦略セット一覧を取得",
)
def list_strategy_sets(db: Session = Depends(get_db)) -> list[dict]:
    """戦略セット一覧を取得する。"""
    return StrategySetService(db).list_all()


@router.post(
    "/",
    response_model=StrategySetResponse,
    status_code=status.HTTP_201_CREATED,
    summary="戦略セットを作成",
)
def create_strategy_set(body: StrategySetCreate, db: Session = Depends(get_db)) -> dict:
    """戦略セットを新規作成する。"""
    return StrategySetService(db).create(body)


@router.get("/{set_id}", response_model=StrategySetDetailResponse, summary="戦略セット詳細を取得")
def get_strategy_set(set_id: uuid.UUID, db: Session = Depends(get_db)) -> dict:
    """戦略セットの詳細を取得する。"""
    detail = StrategySetService(db).get_detail(set_id)
    # セット未存在時は 404。
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return detail


@router.patch("/{set_id}", response_model=StrategySetResponse, summary="戦略セットを更新")
def update_strategy_set(set_id: uuid.UUID, body: StrategySetUpdate, db: Session = Depends(get_db)) -> dict:
    """戦略セットを部分的に更新する。"""
    result = StrategySetService(db).update(set_id, body)
    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return result


@router.delete("/{set_id}", status_code=status.HTTP_204_NO_CONTENT, summary="戦略セットを削除")
def delete_strategy_set(set_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    """戦略セットを削除する。"""
    if not StrategySetService(db).delete(set_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)


@router.post("/{set_id}/activate", response_model=StrategySetResponse, summary="戦略セットを有効化")
def activate_strategy_set(set_id: uuid.UUID, db: Session = Depends(get_db)) -> dict:
    """戦略セットを有効化する。"""
    try:
        return StrategySetService(db).activate(set_id)
    except StrategySetNotFoundError:
        # 有効化対象が見つからない場合は 404。
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)


@router.get("/{set_id}/strategies", response_model=list[StrategySetStrategyResponse], summary="セット内の戦略一覧")
def list_set_strategies(set_id: uuid.UUID, db: Session = Depends(get_db)) -> list[dict]:
    """セット内の戦略一覧を取得する。"""
    return StrategySetService(db).list_strategies(set_id)


@router.post(
    "/{set_id}/strategies",
    response_model=StrategySetStrategyResponse,
    status_code=status.HTTP_201_CREATED,
    summary="セットに戦略を紐づけ",
    description="登録済み StrategyConfig のIDを指定してセットに追加します。",
)
def add_strategy_to_set(set_id: uuid.UUID, body: StrategySetStrategyCreate, db: Session = Depends(get_db)) -> dict:
    """セットに戦略を紐づける。"""
    try:
        return StrategySetService(db).add_strategy(set_id, body)
    except StrategySetNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="セットが見つかりません")


@router.patch("/{set_id}/strategies/{item_id}", response_model=StrategySetStrategyResponse, summary="セット内の戦略を更新")
def update_set_strategy(set_id: uuid.UUID, item_id: uuid.UUID, body: StrategySetStrategyUpdate, db: Session = Depends(get_db)) -> dict:
    """セット内の戦略を更新する。"""
    result = StrategySetService(db).update_strategy(set_id, item_id, body)
    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return result


@router.delete("/{set_id}/strategies/{item_id}", status_code=status.HTTP_204_NO_CONTENT, summary="セットから戦略を外す")
def remove_strategy_from_set(set_id: uuid.UUID, item_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    """セットから戦略の紐づけを外す。"""
    if not StrategySetService(db).remove_strategy(set_id, item_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)


@router.get("/{set_id}/symbols", response_model=list[StrategySetSymbolResponse], summary="セット内の監視銘柄一覧")
def list_set_symbols(set_id: uuid.UUID, db: Session = Depends(get_db)) -> list[dict]:
    """セット内の監視銘柄一覧を取得する。"""
    return StrategySetService(db).list_symbols(set_id)


@router.post(
    "/{set_id}/symbols",
    response_model=StrategySetSymbolResponse,
    status_code=status.HTTP_201_CREATED,
    summary="セットに監視銘柄を紐づけ",
    description="登録済み WatchlistItem のIDを指定してセットに追加します。",
)
def add_symbol_to_set(set_id: uuid.UUID, body: StrategySetSymbolCreate, db: Session = Depends(get_db)) -> dict:
    """セットに監視銘柄を紐づける。"""
    try:
        return StrategySetService(db).add_symbol(set_id, body)
    except StrategySetNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="セットが見つかりません")


@router.delete("/{set_id}/symbols/{item_id}", status_code=status.HTTP_204_NO_CONTENT, summary="セットから監視銘柄を外す")
def remove_symbol_from_set(set_id: uuid.UUID, item_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    """セットから監視銘柄の紐づけを外す。"""
    if not StrategySetService(db).remove_symbol(set_id, item_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
