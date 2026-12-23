from rest_framework.permissions import BasePermission
from .models import User


class HasRole(BasePermission):
    allowed_roles = ()

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and user.is_active
            and user.role in self.allowed_roles
        )


class IsAdmin(HasRole):
    allowed_roles = (User.Role.ADMIN,)


class IsRecruiter(HasRole):
    allowed_roles = (User.Role.RECRUITER,)


class IsCandidate(HasRole):
    allowed_roles = (User.Role.CANDIDATE,)


class IsAdminOrRecruiter(HasRole):
    allowed_roles = (User.Role.ADMIN, User.Role.RECRUITER)
