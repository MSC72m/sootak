"""Entitlement middleware for checking user permissions."""

import logging
from functools import wraps
from typing import Any, Callable

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.modules.billing.application.entitlement_service import (
    EntitlementError,
    EntitlementService,
    FeatureNotAvailableError,
    InsufficientCreditsError,
    RateLimitExceededError,
)
from sootak.modules.billing.domain.enums import AIFeatureType

logger = logging.getLogger(__name__)


def require_transcription_entitlement(estimated_duration_sec: float | None = None):
    """
    Decorator to check transcription entitlement before endpoint execution.
    
    Args:
        estimated_duration_sec: Estimated audio duration (if known)
    """
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            # Extract user_id and session from kwargs
            user_id = kwargs.get("user_id")
            session: AsyncSession | None = kwargs.get("session")
            
            if not user_id or not session:
                # If not in kwargs, try to get from dependency injection
                # This is a simplified version - in production, use proper DI
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Missing required dependencies",
                )
            
            entitlement_service = EntitlementService(session)
            
            try:
                # Get duration from request body if not provided
                duration = estimated_duration_sec
                if duration is None:
                    # Try to extract from request body
                    body = kwargs.get("body")
                    if body and hasattr(body, "estimated_duration_sec"):
                        duration = body.estimated_duration_sec
                    else:
                        # Default to 60 seconds if not provided
                        duration = 60.0
                
                # Check entitlement
                await entitlement_service.check_transcription_entitlement(
                    user_id=user_id,
                    estimated_duration_sec=duration,
                )
                
                # If check passes, execute the endpoint
                return await func(*args, **kwargs)
            
            except InsufficientCreditsError as exc:
                raise HTTPException(
                    status_code=status.HTTP_402_PAYMENT_REQUIRED,
                    detail={
                        "error_code": exc.error_code,
                        "message": exc.args[0],
                        "details": exc.details,
                    },
                )
            except FeatureNotAvailableError as exc:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": exc.error_code,
                        "message": exc.args[0],
                        "details": exc.details,
                    },
                )
            except RateLimitExceededError as exc:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail={
                        "error_code": exc.error_code,
                        "message": exc.args[0],
                        "details": exc.details,
                    },
                )
            except EntitlementError as exc:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": exc.error_code,
                        "message": exc.args[0],
                        "details": exc.details,
                    },
                )
        
        return wrapper
    return decorator


def require_ai_feature_entitlement(feature_type: AIFeatureType):
    """
    Decorator to check AI feature entitlement before endpoint execution.
    
    Args:
        feature_type: Type of AI feature being accessed
    """
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            # Extract user_id and session from kwargs
            user_id = kwargs.get("user_id")
            session: AsyncSession | None = kwargs.get("session")
            
            if not user_id or not session:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Missing required dependencies",
                )
            
            entitlement_service = EntitlementService(session)
            
            try:
                # Check entitlement
                await entitlement_service.check_ai_feature_entitlement(
                    user_id=user_id,
                    feature_type=feature_type,
                )
                
                # If check passes, execute the endpoint
                return await func(*args, **kwargs)
            
            except InsufficientCreditsError as exc:
                raise HTTPException(
                    status_code=status.HTTP_402_PAYMENT_REQUIRED,
                    detail={
                        "error_code": exc.error_code,
                        "message": exc.args[0],
                        "details": exc.details,
                    },
                )
            except FeatureNotAvailableError as exc:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": exc.error_code,
                        "message": exc.args[0],
                        "details": exc.details,
                    },
                )
            except RateLimitExceededError as exc:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail={
                        "error_code": exc.error_code,
                        "message": exc.args[0],
                        "details": exc.details,
                    },
                )
            except EntitlementError as exc:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": exc.error_code,
                        "message": exc.args[0],
                        "details": exc.details,
                    },
                )
        
        return wrapper
    return decorator


async def check_entitlement_for_transcription(
    user_id: str,
    session: AsyncSession,
    estimated_duration_sec: float,
) -> dict[str, Any]:
    """
    Helper function to check transcription entitlement.
    
    Args:
        user_id: User ID
        session: Database session
        estimated_duration_sec: Estimated audio duration
    
    Returns:
        Entitlement details
    
    Raises:
        HTTPException: If entitlement check fails
    """
    entitlement_service = EntitlementService(session)
    
    try:
        return await entitlement_service.check_transcription_entitlement(
            user_id=user_id,
            estimated_duration_sec=estimated_duration_sec,
        )
    except InsufficientCreditsError as exc:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail={
                "error_code": exc.error_code,
                "message": exc.args[0],
                "details": exc.details,
            },
        )
    except EntitlementError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error_code": exc.error_code,
                "message": exc.args[0],
                "details": exc.details,
            },
        )


async def check_entitlement_for_ai_feature(
    user_id: str,
    session: AsyncSession,
    feature_type: AIFeatureType,
) -> dict[str, Any]:
    """
    Helper function to check AI feature entitlement.
    
    Args:
        user_id: User ID
        session: Database session
        feature_type: Type of AI feature
    
    Returns:
        Entitlement details
    
    Raises:
        HTTPException: If entitlement check fails
    """
    entitlement_service = EntitlementService(session)
    
    try:
        return await entitlement_service.check_ai_feature_entitlement(
            user_id=user_id,
            feature_type=feature_type,
        )
    except InsufficientCreditsError as exc:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail={
                "error_code": exc.error_code,
                "message": exc.args[0],
                "details": exc.details,
            },
        )
    except FeatureNotAvailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error_code": exc.error_code,
                "message": exc.args[0],
                "details": exc.details,
            },
        )
    except EntitlementError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error_code": exc.error_code,
                "message": exc.args[0],
                "details": exc.details,
            },
        )
