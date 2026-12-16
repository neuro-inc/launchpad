# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is **Apolo Launchpad**, a Next.js 16 application that serves as a web-based portal for managing cloud-native applications. It provides a user interface for browsing, accessing, and managing applications deployed on Kubernetes infrastructure. The app uses NextAuth for authentication via Keycloak and communicates with a backend API server.

## Key Development Commands

```bash
# Development
npm run start          # Start development server with Turbopack (http://localhost:3000)

# Building
npm run build        # Production build

# Linting
npm run lint         # Run both TypeScript and ESLint checks
npm run lint:ts      # TypeScript type checking only (tsc --noEmit)
npm run lint:eslint  # ESLint only (checks ./src directory)

# Production
npm run start:build        # Start production server
```

## Architecture Overview

### Authentication Flow

The application uses a custom authentication system built on NextAuth with Keycloak:

1. **Dynamic Configuration**: Authentication config is fetched at runtime from the backend API (`/config` endpoint) rather than being hardcoded. `getRawConfig()` in `src/features/auth.feature.ts` caches it.

2. **Token Management**: JWT tokens are refreshed on the first JWT callback after the access token expires, via `refreshAccessToken()` in `src/features/auth.feature.ts`.

3. **Middleware Protection**: All routes except `/auth` and `/logout` require authentication, and `/admin` also requires the `admin` role (see `proxy()` in `src/proxy.ts`). Unauthenticated users are redirected to `/auth`, authenticated users accessing `/auth` are redirected to `/apps`.

4. **Multi-Environment URLs**: The app dynamically determines its URLs at runtime:
   - In local development: the API URL is derived from `NEXT_PUBLIC_SITE_URL`, which must be a real Launchpad app URL
   - In production: API hostname is derived by appending `-api` to the first label of the web hostname (see `deriveServerApiUrl()` in `src/utils/helpers/serverApiUrl.ts`)

### API Request Pattern

App data requests use the unified `request()` function in `src/utils/helpers/request.ts`. The auth cookie sync, the logout page, and `/config` calls use `fetch` or `fetchWithRetry` directly. `request()`:
- Automatically detects client vs server context
- Injects the appropriate authentication token
- Handles errors consistently
- Prepends the correct API base URL

### Data Flow Architecture

1. **Server and Client Components**: Server Components such as `src/app/apps/AppsPage.tsx` load config through `getConfig()` in `src/actions/server.actions.ts`. Client Components such as `src/app/apps/AppsListClient.tsx` fetch API data with `request()`
2. **Formatting Layer**: API responses (typically snake_case) are converted to camelCase via `formatToCamelCase()` before being passed to components
3. **Type Safety**: All API responses and data structures have TypeScript types in `src/types/`

### Component Organization

- `src/components/Shared/`: Reusable UI primitives (Button, Modal, Table, Fields, etc.)
- `src/components/Ui/`: Application-specific composed components (Layout, LogoutButton, etc.)
- `src/components/Apps/`: App-specific components for the applications listing
- `src/components/Admin/`: Components for the admin pages
- `src/components/Modals/`: Modal dialogs
- `src/components/Theme/`: Theming components (logo, container)

### Styling System

The project uses Tailwind CSS with extensive custom configuration:

- **Custom Typography Scale**: Uses semantic font sizes (h0-h7, headline, body, footnote, caption, button) defined in the `fontSize` object in `tailwind.config.ts`
- **Color System**: Custom palette with neural grays, system colors (error/warning/success), and brand colors (primary/secondary/rebecca)
- **Responsive Breakpoints**: Custom breakpoints (sm: ≤600px, md: 601-1024px, lg: ≥1025px, plus hdp and hd variants)
- **Utilities**: `clsx` for conditional classes, `tailwind-merge` for class merging, `tailwind-variants` for variant-based styling

### Path Aliases (tsconfig.json)

The project uses extensive path aliases for cleaner imports:

```typescript
@actions/*      → src/actions/*
@components     → src/components (or @components/* for subpaths)
@constants      → src/constants
@features       → src/features
@typings        → src/types
@utils          → src/utils
@styles/*       → src/styles/*
```

Always use these aliases in imports rather than relative paths.

### State Management

- **nuqs**: URL-based state management (see `NuqsAdapter` in root layout)
- **use-immer**: Installed, currently unused
- **React 19**: Uses the latest React features

### Error Monitoring

Sentry is wired only at build time through the `withSentryConfig()` call in `next.config.ts`, which uploads source maps. There is no runtime `Sentry.init`.

## Important Patterns

### Environment-Aware URL Resolution

The app needs to work both in local development (deriving the API URL from `NEXT_PUBLIC_SITE_URL`) and in production (using hostname-based API discovery). Always use `getSiteUrl()` and `getServerApiUrl()` from `src/utils/helpers/getSiteUrl.ts` rather than hardcoding URLs.

### Server vs Client Components

The Next.js 16 App Router defaults to Server Components. Be mindful of:
- Use `'use client'` directive only when needed (hooks, event handlers, browser APIs)
- Keep data fetching in Server Components when possible
- Use `request()` which automatically handles server vs client contexts

### Type Definitions in dev-types/

The `src/dev-types/` directory contains augmented type definitions for:
- NextAuth session types (`next-auth.d.ts`)
- React types (`react-types.d.ts`, `react-app-env.d.ts`)
- Day.js plugin types (`dayjs-types.d.ts`)

These extend library types to match the application's usage patterns.

## Common Development Workflows

### Adding a New Page

1. Create page in `src/app/[route]/page.tsx` (or `page.ts` if re-exporting)
2. If the page needs metadata, export `generateMetadata()` function
3. Create the actual component in a separate file (e.g., `[Route]Page.tsx`)
4. Add route constant to `src/constants/path.constants.ts`
5. Update `proxy()` in `src/proxy.ts` (`isProtected`, `isAdminRoute`) if the route needs special auth handling. Change `config.matcher` only to exclude a path from the proxy

### Adding a New Component

1. Create component in appropriate directory under `src/components/`
2. Export from the directory's `index.ts`, when it has one, for cleaner imports
3. Use path aliases (@components) in imports
4. Apply Tailwind classes using the custom design system tokens
5. Consider using `tailwind-variants` for components with multiple visual variants

### Working with API Data

1. Define TypeScript types in `src/types/`
2. Use `request<YourType>()` for API calls
3. Apply `formatToCamelCase()` if the API returns snake_case
4. Handle errors gracefully (API calls can fail in development if backend is unavailable)

### Testing Considerations

No `test` script is configured. Existing tests use `node:test`. When adding tests:
- Consider Jest with React Testing Library for component tests
- Use `@testing-library/react` for user-centric testing
- Mock the `request()` utility to avoid live API calls
- Test both authenticated and unauthenticated states

## Configuration Files

- `.env.example`: Environment variable template (NEXT_PUBLIC_ENVIRONMENT, SENTRY_AUTH_TOKEN, SENTRY_DSN, NEXTAUTH_SECRET, KEYCLOAK_CLIENT_SECRET, NEXT_PUBLIC_SITE_URL)
- `next.config.ts`: Next.js configuration with Sentry integration
- `tailwind.config.ts`: Extensive Tailwind customization
- `tsconfig.json`: TypeScript configuration with path aliases

## Notes on Dependencies

- **FontAwesome Pro**: The project uses FontAwesome Pro icons (requires authentication/license)
- **Radix UI**: Uses Radix primitives for accessible components (Dialog, Popover, Select, Tooltip)
- **Sentry**: Build-time source map upload
- **Next.js 16**: Uses latest App Router patterns
- **React 19**: Latest React version with improved hooks and server components
