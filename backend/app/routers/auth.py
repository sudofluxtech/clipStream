"""Registration, sign-in and profiles."""
import asyncio

from fastapi import APIRouter, Depends, Request

from .. import security
from ..errors import field_error, not_found, unauthorized
from ..schemas import AccessOut, LoginIn, MeOut, MePatch, ProfileOut, RefreshIn, RegisterIn, TokensOut
from ..security import RateLimit, Viewer, create_token, current_viewer, read_token
from ..store import EmailTaken, UsernameTaken

router = APIRouter(prefix="/api", tags=["accounts"])
register_limit = RateLimit(calls=20, seconds=600)
login_limit = RateLimit(calls=20, seconds=60)
EMAIL_TAKEN = "An account with this email already exists."


def me_out(user: dict) -> dict:
    return {"id": user["uid"], **{k: user[k] for k in ("username", "email", "bio", "date_joined")}}


@router.post("/auth/register/", status_code=201, response_model=MeOut, dependencies=[Depends(register_limit)])
async def register(body: RegisterIn, request: Request):
    if problem := security.password_problem(body.password, body.username, body.email):
        raise field_error("password", problem)
    # Hashing is deliberately slow CPU work; a thread keeps the event loop free for other requests.
    password_hash = await asyncio.to_thread(security.hash_password, body.password)
    try:
        return me_out(await request.app.state.store.create_user(body.username, body.email, password_hash))
    except EmailTaken as exc:
        raise field_error("email", EMAIL_TAKEN) from exc
    except UsernameTaken as exc:
        raise field_error("username", "A user with that username already exists.") from exc


@router.post("/auth/token/", response_model=TokensOut, dependencies=[Depends(login_limit)])
async def sign_in(body: LoginIn, request: Request):
    state = request.app.state
    user = await state.store.get_user(body.username)
    if not await asyncio.to_thread(security.verify_password, body.password, user and user["password_hash"]):
        raise unauthorized("No active account found with the given credentials")
    viewer = Viewer(uid=user["uid"], username=user["username"])
    return {kind: create_token(state.settings, viewer, kind) for kind in ("access", "refresh")}


@router.post("/auth/token/refresh/", response_model=AccessOut)
async def refresh(body: RefreshIn, request: Request):
    settings = request.app.state.settings
    return {"access": create_token(settings, read_token(settings, body.refresh, "refresh"), "access")}


@router.get("/auth/me/", response_model=MeOut)
async def me(request: Request, viewer: Viewer = Depends(current_viewer)):
    user = await request.app.state.store.get_user(viewer.username)
    if user is None:
        raise unauthorized("User not found.")
    return me_out(user)


@router.patch("/auth/me/", response_model=MeOut)
async def edit_me(body: MePatch, request: Request, viewer: Viewer = Depends(current_viewer)):
    try:
        user = await request.app.state.store.update_user(viewer.username, body.model_dump(exclude_none=True))
    except EmailTaken as exc:
        raise field_error("email", EMAIL_TAKEN) from exc
    if user is None:
        raise unauthorized("User not found.")
    return me_out(user)


@router.get("/users/{username}/", response_model=ProfileOut)
async def profile(username: str, request: Request):
    store = request.app.state.store
    user = await store.get_user(username)
    if user is None:
        raise not_found()
    return {**user, **await store.author_statistics(user["uid"])}
