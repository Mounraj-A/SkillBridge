# Frontend Security Notes

## Token Storage Limitation (P4 Shell)
- Both `accessToken` and `refreshToken` are stored **strictly in memory** via Zustand (`frontend/src/features/auth/store.ts`) — never in `localStorage` or `sessionStorage`.
- **Known limitation:** Because tokens are not persisted across browser reloads, a **full page reload clears the in-memory session and requires the user to sign in again**.
- **Planned resolution:** Revisit in the security-hardening phase (P9) by storing the rotating refresh token in an `HttpOnly`, `Secure`, `SameSite` cookie issued by FastAPI so silent session restoration works across page reloads without exposing tokens to JavaScript.

## Client Route Guards
- React Router guards (`RoleGuard.tsx`) provide **UX routing convenience only**.
- All authorization and resource-ownership checks are enforced by the FastAPI backend (`backend/app/core/rbac.py`).
