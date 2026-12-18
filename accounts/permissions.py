"""Who may do what (FR-02, Q-AUTH-02).

Employees: view the Dashboard. Adding Products, editing Products and recording
restocks are on by default, and the Owner can switch each one off per Employee
on the Team page.
Owner-only: delete (archive) Products, Supply rules, the Low-Stock schedule,
the Faire connection, inviting users, uploads, opening balances, the review list.
"""
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect


def company_required(view):
    """Signed in AND belongs to a Company."""

    @login_required
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if request.company is None:
            return redirect("signup")
        return view(request, *args, **kwargs)

    return wrapper


def owner_required(view):
    """Only Owners may use this screen; Employees get 'Permission denied'."""

    @company_required
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.membership.is_owner:
            raise PermissionDenied("Only Owners can do this.")
        return view(request, *args, **kwargs)

    return wrapper


def permission_required(permission):
    """Employees need this switch turned on by the Owner; Owners always pass."""

    def decorator(view):
        @company_required
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.membership.allows(permission):
                raise PermissionDenied("Your Owner has turned this off for your account.")
            return view(request, *args, **kwargs)

        return wrapper

    return decorator
