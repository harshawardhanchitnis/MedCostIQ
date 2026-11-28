from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.database import get_db
from ...core.rate_limiter import auth_limit, refresh_limit
from ...core.security import get_current_user
from ...db.models import User
from . import service
from .schemas import LoginRequest, RegisterRequest, TokenResponse, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", status_code=status.HTTP_201_CREATED, response_model=UserOut,
             dependencies=[Depends(auth_limit)])
async def register(body: RegisterRequest, request: Request, session: AsyncSession = Depends(get_db)) -> User:
    return await service.register(session, request, body)


@router.post("/login", response_model=TokenResponse, dependencies=[Depends(auth_limit)])
async def login(body: LoginRequest, request: Request, response: Response,
                session: AsyncSession = Depends(get_db)) -> TokenResponse:
    return await service.login(session, request.app.state.settings, request, response, body.email, body.password)


@router.post("/refresh", response_model=TokenResponse, dependencies=[Depends(refresh_limit)])
async def refresh(request: Request, response: Response, session: AsyncSession = Depends(get_db)) -> TokenResponse:
    return await service.rotate(session, request.app.state.settings, request, response)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, response: Response, session: AsyncSession = Depends(get_db)) -> Response:
    await service.logout(session, request.app.state.settings, request, response)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user)) -> User:
    return user
