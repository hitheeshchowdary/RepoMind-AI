from fastapi import APIRouter


router = APIRouter()

# The temporary backend-directory parsing endpoint
# has been removed for security reasons.
#
# Repository ingestion is handled exclusively
# through the repository upload API.