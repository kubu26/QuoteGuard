# Mixed quote fixtures

The five fictional offers under `live/` all quote 1,250 sensor adapters per
year. Alderfen includes a separate NRE fee. Felsenquell uses German currency
formatting, high tooling and a 1,600-piece minimum order. Sedgehaven includes
tooling in its unit price. Merrowgate quotes per 100 pieces, gives lead time in
weeks and includes engineering in its piece price. Quincefield has three
annual price breaks. Their payment terms differ.

The fixtures use native macOS CUPS text-to-PDF, Quartz raster-to-PDF and a
small PDF generator. The scan is outside `live/` so the five-quote run
contains five readable offers. Local tests exercise it as a sixth input
and check that it receives the manual-review status.
