export const namespace = { name: 'CI 検証用', url: 'example.com' };

let calls = 0;

export const routes = [
    {
        path: '/news',
        name: '固定記事',
        maintainers: [],
        handler: async () => {
            calls += 1;
            return {
                title: 'CI 検証フィード',
                link: 'https://example.com/',
                item: [
                    {
                        title: 'CI 検証記事',
                        link: 'https://example.com/ci-item',
                        // 再実行されると本文が変わるため、キャッシュ無効化も検出できる。
                        description: `<p>検証専用の記事本文。ハンドラー実行回数: ${calls}</p>`,
                        pubDate: '2026-01-01T00:00:00Z',
                    },
                ],
            };
        },
    },
];
