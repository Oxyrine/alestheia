"""People, the activity log, a person's own account, and the one-time link that sets a password.

Nothing here can be changed from a demo session: the demo is shared, so whatever is typed would be public."""
from collections.abc import Callable
from datetime import datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from dlra.web import accounts, auth, links


def build(templates, clock: Callable[[], datetime]) -> APIRouter:
    router = APIRouter()
    admin = Depends(auth.require("people"))
    anyone = Depends(auth.require())
    staff_only = [Depends(auth.not_in_demo)]

    def page(request: Request, name: str, status_code: int = 200, **context) -> HTMLResponse:
        return templates.TemplateResponse(request, name, {
            "csrf": auth.csrf_token(request), "flash": request.session.pop("flash", ""), **context},
            status_code=status_code)

    def show_link(request: Request, name: str, token: str) -> None:
        request.session["person_link"] = {"name": name, "url": f"{links.base_url(request)}/invite/{token}"}

    @router.get("/people", response_class=HTMLResponse, dependencies=[admin])
    async def people(request: Request, team=Depends(auth.team)):
        return page(request, "people.html", people=accounts.people(team), roles=accounts.ROLES,
                    link=request.session.pop("person_link", None), hours=accounts.INVITE_HOURS)

    @router.post("/people", dependencies=staff_only)
    async def add(request: Request, name: str = Form(""), email: str = Form(""), role: str = Form(""),
                  csrf: str = Form(""), user=admin, team=Depends(auth.team)):
        auth.check_csrf(request, csrf)
        try:
            token = accounts.invite(team, name, email, role, clock())
        except accounts.AccountError as error:
            return page(request, "people.html", 422, people=accounts.people(team), roles=accounts.ROLES, link=None,
                        hours=accounts.INVITE_HOURS, error=str(error), form={"name": name, "email": email, "role": role})
        added = accounts.by_email(team, email)
        accounts.log(team, user["id"], "added_person", clock(), added["name"], role)
        show_link(request, added["name"], token)
        return RedirectResponse("/people", 303)

    @router.post("/people/{user_id}/{action}", dependencies=staff_only)
    async def change(request: Request, user_id: str, action: str, role: str = Form(""), csrf: str = Form(""),
                     user=admin, team=Depends(auth.team)):
        auth.check_csrf(request, csrf)
        person = accounts.get(team, user_id)
        if person is None or action not in ("role", "link", "deactivate", "reactivate"):
            raise HTTPException(404)
        try:
            if action == "role":
                accounts.set_role(team, user_id, role)
                done, detail = "changed_role", f"{person['role']} to {role}"
                request.session["flash"] = f"{person['name']} is now {role}."
            elif action == "deactivate":
                accounts.deactivate(team, user_id)
                done, detail = "deactivated_person", ""
                request.session["flash"] = f"{person['name']} can no longer log in. Their cases have no owner now."
            else:
                make = accounts.password_link if action == "link" else accounts.reactivate
                show_link(request, person["name"], make(team, user_id, clock()))
                done, detail = "created_password_link" if action == "link" else "reactivated_person", ""
            accounts.log(team, user["id"], done, clock(), person["name"], detail)
        except accounts.AccountError as error:
            request.session["flash"] = f"Not changed: {error}"
        return RedirectResponse("/people", 303)

    @router.get("/activity", response_class=HTMLResponse, dependencies=[admin])
    async def activity(request: Request, person: str = "", team=Depends(auth.team)):
        return page(request, "activity.html", rows=accounts.activity(team, person), people=accounts.people(team),
                    person=person)

    @router.get("/account", response_class=HTMLResponse, dependencies=[anyone])
    async def account(request: Request):
        return page(request, "account.html", roles=accounts.ROLES)

    @router.post("/account/name", dependencies=staff_only)
    async def rename(request: Request, name: str = Form(""), csrf: str = Form(""), user=anyone,
                     team=Depends(auth.team)):
        auth.check_csrf(request, csrf)
        try:
            accounts.rename(team, user["id"], name)
        except accounts.AccountError as error:
            return page(request, "account.html", 422, roles=accounts.ROLES, name_error=str(error))
        accounts.log(team, user["id"], "changed_name", clock(), detail=f"was {user['name']}")
        request.session["flash"] = "Your name is saved."
        return RedirectResponse("/account", 303)

    @router.post("/account/password", dependencies=staff_only)
    async def change_password(request: Request, current: str = Form("", max_length=1000), password: str = Form(""),
                              csrf: str = Form(""), user=anyone, team=Depends(auth.team)):
        auth.check_csrf(request, csrf)
        if not auth.login_limiter.allow(user["email"].casefold()):
            error = "Too many attempts. Wait a minute and try again."
        elif not auth.verify_password(current, user["password_hash"] or auth.UNKNOWN):
            error = "Your current password is wrong."
        else:
            error = auth.password_problem(password)
        if error:
            return page(request, "account.html", 422, roles=accounts.ROLES, password_error=error)
        accounts.set_password(team, user["id"], auth.hash_password(password))
        accounts.log(team, user["id"], "changed_password", clock())
        auth.sign_in(request, accounts.get(team, user["id"]))  # this browser stays signed in, the others do not
        request.session["flash"] = "Your password is changed. Other devices have been logged out."
        return RedirectResponse("/account", 303)

    # The link is for staff, whatever session this browser holds, so it always opens the staff file.
    @router.get("/invite/{token}", response_class=HTMLResponse)
    async def invite(request: Request, token: str):
        with accounts.opened(request.app.state.staff_accounts) as conn:
            person = accounts.invited(conn, token, clock())
        return page(request, "invite.html", 200 if person else 404, person=person)

    @router.post("/invite/{token}", response_class=HTMLResponse)
    async def accept(request: Request, token: str, password: str = Form(""), csrf: str = Form("")):
        auth.check_csrf(request, csrf)
        with accounts.opened(request.app.state.staff_accounts) as conn:
            person = accounts.invited(conn, token, clock())
            if person and (error := auth.password_problem(password)):
                return page(request, "invite.html", 422, person=person, error=error)
            person = person and accounts.accept_invite(conn, token, auth.hash_password(password), clock())
            if not person:
                return page(request, "invite.html", 404, person=None)
            accounts.log(conn, person["id"], "set_password", clock())
        auth.sign_in(request, person)
        return RedirectResponse("/", 303)

    return router
