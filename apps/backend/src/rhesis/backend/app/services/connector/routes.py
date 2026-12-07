"""Which SDK connections serve each project, function and metric.

A route is a string. ``{project_id}:{environment}`` is live while any connection
registered there is up. ``{project_key}:function:{name}``,
``{project_key}:metric:{name}`` and ``{project_key}:probe:{name}`` name one function,
metric or probe in it. Each route maps
to the connections that serve it, newest registration last; the newest one gets
the calls, and the next one takes over when it leaves. Redis mirrors every route
as ``ws:routing:{route}`` -> the replica holding its newest connection.
"""

from enum import Enum
from typing import Dict, Iterable, List, NamedTuple, Optional, Set

REDIS_ROUTE_PREFIX = "ws:routing:"
# Routing keys expire after ROUTE_TTL_SECONDS; each connection's heartbeat refreshes
# them at most every ROUTE_HEARTBEAT_SECONDS, and claims the ones nobody holds.
ROUTE_TTL_SECONDS = 30
ROUTE_HEARTBEAT_SECONDS = 10


class RouteKind(str, Enum):
    FUNCTION = "function"
    METRIC = "metric"
    PROBE = "probe"


class ParsedRoute(NamedTuple):
    environment: str
    kind: Optional[RouteKind]
    name: Optional[str]


def project_route(project_id: str, environment: str) -> str:
    return f"{project_id}:{environment.lower()}"


def name_route(project_key: str, kind: RouteKind, name: str) -> str:
    return f"{project_key}:{kind.value}:{name}"


def name_route_prefix(project_key: str, kind: RouteKind) -> str:
    return f"{project_key}:{kind.value}:"


def redis_route_key(route: str) -> str:
    return f"{REDIS_ROUTE_PREFIX}{route}"


def released_route_key(route: str) -> str:
    """Set for one heartbeat after a replica gives a route up, while another may claim it."""
    return f"ws:routing-released:{route}"


def metric_route_key(organization_id: str, metric_name: str) -> str:
    """Redis key holding the connection that registered this metric for the organization."""
    return f"ws:metric:{organization_id}:{metric_name}"


def parse_route(project_id: str, route: str) -> Optional[ParsedRoute]:
    """Split a route of *project_id* into environment, kind and name."""
    if not route.startswith(f"{project_id}:"):
        return None
    environment, _, rest = route[len(project_id) + 1 :].partition(":")
    if not rest:
        return ParsedRoute(environment, None, None)
    kind, _, name = rest.partition(":")
    try:
        return ParsedRoute(environment, RouteKind(kind), name)
    except ValueError:
        return None


class RouteTable:
    """Routes to the connections that serve them, newest registration last."""

    def __init__(self) -> None:
        self._connections: Dict[str, List[str]] = {}
        self._routes: Dict[str, Set[str]] = {}

    def add(self, route: str, connection_id: str) -> Optional[str]:
        """Make *connection_id* the newest server of *route*.

        Returns the connection that served it until now, if that was another one.
        """
        serving = self._connections.setdefault(route, [])
        previous = serving[-1] if serving else None
        if connection_id in serving:
            serving.remove(connection_id)
        serving.append(connection_id)
        self._routes.setdefault(connection_id, set()).add(route)
        return previous if previous != connection_id else None

    def discard(self, route: str, connection_id: str) -> None:
        serving = self._connections.get(route)
        if serving and connection_id in serving:
            serving.remove(connection_id)
            if not serving:
                del self._connections[route]
        routes = self._routes.get(connection_id)
        if routes is not None:
            routes.discard(route)
            if not routes:
                del self._routes[connection_id]

    def remove_connection(self, connection_id: str) -> Set[str]:
        """Drop every route of *connection_id*; returns the routes it served."""
        routes = set(self._routes.get(connection_id, set()))
        for route in routes:
            self.discard(route, connection_id)
        return routes

    def owner(self, route: str) -> Optional[str]:
        serving = self._connections.get(route)
        return serving[-1] if serving else None

    def routes_of(self, connection_id: str) -> Set[str]:
        return set(self._routes.get(connection_id, set()))

    def routes_under(self, prefix: str) -> List[str]:
        return [route for route in self._connections if route.startswith(prefix)]

    def names_of(self, connection_id: str, prefix: str) -> Set[str]:
        return {
            route[len(prefix) :]
            for route in self._routes.get(connection_id, set())
            if route.startswith(prefix)
        }


def routes_for(project_key: str, kind: RouteKind, names: Iterable[str]) -> Set[str]:
    return {name_route(project_key, kind, name) for name in names}
