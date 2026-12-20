import { useState } from 'react'
import { useSearchParams } from 'react-router'
import { Camera, Images } from 'lucide-react'
import { GeneratorPage, ResultsHeading } from '@/components/generate/GeneratorPage'
import { MediaGrid } from '@/components/media/MediaGrid'
import { EmptyState, ErrorState } from '@/components/studio/states'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { flatItems, useMediaList } from '@/hooks/useMedia'
import { useProducts, useShootOptions } from '@/hooks/useProductShoot'
import type { ShootTab } from '@/lib/productShoot'
import { MoreTab } from './MoreTab'
import { NewProductTab } from './NewProductTab'
import { OnModelTab } from './OnModelTab'
import { PhotosTab } from './PhotosTab'
import { ProductStrip } from './ProductStrip'
import { VideosTab } from './VideosTab'

const TABS: { id: ShootTab; label: string }[] = [
  { id: 'new', label: 'New product' },
  { id: 'photos', label: 'Photos' },
  { id: 'videos', label: 'Videos' },
  { id: 'model', label: 'On a model' },
  { id: 'more', label: 'More' },
]

export function ProductShootPage() {
  const [params, setParams] = useSearchParams()
  const known = useProducts()
  // someone with no products yet starts where they can make one
  const tab = (TABS.find((t) => t.id === params.get('tab'))?.id ?? (known.data && !known.data.length ? 'new' : 'photos')) as ShootTab
  const [products, setProducts] = useState<string[]>([])
  const [videoFrom, setVideoFrom] = useState<string | null>(params.get('image'))
  const options = useShootOptions()
  const folder = options.data?.folder_id
  const results = useMediaList({ folder_id: folder }, !!folder)
  const items = flatItems(results.data)

  const show = (t: string) => setParams((p) => (p.set('tab', t), p), { replace: true })

  return (
    <GeneratorPage
      label="Product Shoot"
      targets={[
        { id: 'video', label: 'Product video', hint: 'Start a video from this picture', use: (m) => (setVideoFrom(m.id), show('videos')) },
      ]}
    >
      <header className="flex flex-wrap items-center gap-2">
        <Camera aria-hidden className="size-4 text-studio-accent-hover" />
        <h1 className="font-display text-panel font-semibold md:text-title">Product Shoot</h1>
        <p className="text-small text-studio-muted max-lg:hidden">Product photos, packaging, short videos and try-on, from one photo or a few words.</p>
      </header>

      {options.isError ? (
        <ErrorState title="Couldn't open Product Shoot" error={options.error} onRetry={() => options.refetch()} />
      ) : !options.data ? (
        <Skeleton className="h-96 w-full" />
      ) : (
        <Tabs value={tab} onValueChange={show} className="flex flex-col gap-4">
          <TabsList aria-label="Product Shoot" className="self-start">
            {TABS.map((t) => (
              <TabsTrigger key={t.id} value={t.id}>
                {t.label}
              </TabsTrigger>
            ))}
          </TabsList>

          {(tab === 'photos' || tab === 'more') && <ProductStrip picked={products} onPicked={setProducts} max={tab === 'more' ? 1 : 10} />}

          <TabsContent value="new">
            {options.data.new_product && (
              <NewProductTab
                options={options.data.new_product}
                onProduct={(id, go) => {
                  setProducts([id])
                  if (go) show('photos')
                }}
              />
            )}
          </TabsContent>
          <TabsContent value="photos">
            <PhotosTab options={options.data} productIds={products} />
          </TabsContent>
          <TabsContent value="videos">
            <VideosTab options={options.data} imageId={videoFrom} onImage={setVideoFrom} />
          </TabsContent>
          <TabsContent value="model">
            <OnModelTab options={options.data} />
          </TabsContent>
          <TabsContent value="more">
            <MoreTab options={options.data} productId={products[0] ?? null} />
          </TabsContent>
        </Tabs>
      )}

      <ResultsHeading>Your shots</ResultsHeading>
      <MediaGrid
        label="Product Shoot results"
        items={items}
        loading={!folder || results.isPending}
        error={results.isError ? results.error : undefined}
        onRetry={() => results.refetch()}
        hasMore={results.hasNextPage}
        loadingMore={results.isFetchingNextPage}
        onLoadMore={() => results.fetchNextPage()}
        empty={
          <EmptyState icon={<Images />} title="Nothing yet">
            Add a product, pick a scene, and your shots land here. They're also in the Library, in the Product Shoot folder.
          </EmptyState>
        }
      />
    </GeneratorPage>
  )
}
