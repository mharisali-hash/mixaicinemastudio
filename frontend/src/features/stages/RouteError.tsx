import { useRouteError } from 'react-router'
import { RefreshCw, TriangleAlert } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/studio/states'

// A tab that was open across a deploy asks for build files that changed. Browsers word it differently, and
// when main.tsx's reload handler takes over the import comes back empty, so a lazy route reads a field of undefined.
const STALE = /dynamically imported module|Importing a module script failed|error loading dynamically|Cannot read properties of undefined \(reading '[A-Z]/i

const isStaleBuild = (err: unknown) => err instanceof Error && STALE.test(err.message)

/** Shown in place of a route that failed to load or crashed, instead of the router's developer screen. */
export function RouteError() {
  const err = useRouteError()
  const stale = isStaleBuild(err)
  return (
    <main className="flex h-full min-h-[60vh] items-center justify-center">
      <EmptyState
        icon={stale ? <RefreshCw /> : <TriangleAlert />}
        title={stale ? 'Jafat AI Studio was just updated' : 'This page hit a problem'}
        action={
          <>
            <Button variant="primary" onClick={() => window.location.reload()}>
              <RefreshCw aria-hidden />
              Reload
            </Button>
            {/* a plain link, not the router's: the router is what failed */}
            <Button asChild variant="ghost">
              <a href="/">Go to Home</a>
            </Button>
          </>
        }
      >
        {stale ? 'Reload to get the new version. Your work is saved.' : 'Reload to try again. If it keeps happening, go back Home.'}
      </EmptyState>
    </main>
  )
}
