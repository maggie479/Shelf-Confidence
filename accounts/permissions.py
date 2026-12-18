"""Who may do what (FR-02, Q-AUTH-02).

Employees: view the Dashboard, add and edit Products, record restocks.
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
