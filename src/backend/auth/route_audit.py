"""Audit de couverture RBAC : échec du démarrage si une route est oubliée."""
from fastapi import FastAPI
from fastapi.routing import APIRoute

# Routes volontairement publiques. Toute nouvelle route doit être classée.
PUBLIC_ROUTES = {
    ("POST", "/login"), ("POST", "/register"), ("POST", "/logout"),
    ("GET", "/categories"), ("GET", "/statuts"), ("GET", "/themes"),
    ("GET", "/textes-publics"), ("GET", "/textes-publics/{id}"),
    ("GET", "/code-douanes"),
}
# Accès authentifié sans permission métier : session et matrice de navigation.
AUTH_ONLY_ROUTES = {("GET", "/me"), ("GET", "/access")}


def _walk_dependants(dep):
    yield dep.call
    for child in dep.dependencies:
        yield from _walk_dependants(child)


def validate_route_security(app: FastAPI) -> None:
    """Vérifie les routes au démarrage, pas au premier appel utilisateur."""
    errors = []
    actual = set()
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue  # /openapi.json, /docs, /redoc sont des routes FastAPI natives
        calls = tuple(_walk_dependants(route.dependant))
        permissions = [getattr(call, "__rbac_permission__", None) for call in calls]
        has_auth = any(getattr(call, "__name__", "") == "get_current_user" for call in calls)
        for method in route.methods:
            key = (method, route.path)
            actual.add(key)
            if key in PUBLIC_ROUTES:
                continue
            if key in AUTH_ONLY_ROUTES:
                if not has_auth:
                    errors.append(f"{method} {route.path} : authentification absente")
                continue
            if not any(permissions) and not any(getattr(call, "__system_permission__", None) for call in calls):
                errors.append(f"{method} {route.path} : permission RBAC absente")
    for key in (PUBLIC_ROUTES | AUTH_ONLY_ROUTES) - actual:
        errors.append(f"Exception déclarée mais route inexistante : {key}")
    if errors:
        raise RuntimeError("Audit sécurité FastAPI échoué :\n" + "\n".join(sorted(errors)))
