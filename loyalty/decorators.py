from functools import partial, wraps
from http import HTTPStatus
from typing import Callable

from pydantic import BaseModel, TypeAdapter, ValidationError

from loyalty import sql_client
from loyalty.exceptions import BadRequest
from loyalty._router import router


def http_api(
    *,
    method: str,
    pattern: str,
    path_schema: type[BaseModel] | None = None,
    body_schema: type[BaseModel] | None = None,
    query_schema: type[BaseModel] | None = None,
) -> Callable:
    """
    Decorator to simplify creating HTTP API handlers.

    Args:
        method: HTTP method (e.g. "GET", "POST") that this handler will respond to.
        path_schema: Optional Pydantic model class to parse path parameters into.
        body_schema: Optional Pydantic model class to parse the request body into.
        query_schema: Optional Pydantic model class to parse query parameters into.

    Example:
        @http_api(path_schema=ListResultsQuery)
        def list_results(*, path_params: ListResultsQuery, **kwargs):
            results = list_results(query_params)
            return ListResultsResponse(data=results)
    """

    def decorator(func: Callable) -> Callable:
        @wraps(func)
        def wrapper(path_params: dict[str, str], body: bytes, query_params: dict[str, str], **kwargs):
            try:
                conn = sql_client.connect()
                path_params = path_schema.model_validate(path_params) if path_schema else None
                body = body_schema.model_validate_json(body) if body_schema else None
                query_params = query_schema.model_validate(query_params) if query_schema else None
                response = func(
                    conn=conn,
                    path_params=path_params,
                    body=body,
                    query_params=query_params,
                ) or {}
                return HTTPStatus.OK, TypeAdapter(type(response)).dump_python(response, mode="json")
            except ValidationError as e:
                raise BadRequest(f"validation error: {e.errors()}") from e

        router.add(method, pattern, wrapper)
        return wrapper

    return decorator


get = partial(http_api, method="GET")
post = partial(http_api, method="POST")
