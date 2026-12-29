// Black-box acceptance suite. Relies only on the verification contract in TASK.md.
//   node suite.js <base-url> <output-folder>
// Writes acceptance.json and screenshots. Exit code 0 means the suite ran, not that every check passed.
const { start, expect, WAIT } = require('./page.js');

const [base, out] = process.argv.slice(2);
if (!base || !out) { console.error('usage: node suite.js <base-url> <output-folder>'); process.exit(2); }

const KINDS = { html: 'plain HTML', react: 'React', blazor: 'Blazor' };
const LIMIT = { change: 300, all: 500, scroll: 200 }; // milliseconds, from TASK.md
const pause = ms => new Promise(ok => setTimeout(ok, ms));

(async () => {
  const orders = (await import('../data/generate.mjs')).orders();
  const { blocked, session, heading, row, ids, until, begins, shows, sort, filter, toggle, nested, picture, check, finish } = await start(base, out);

  // What the table has to show, worked out here from the data.
  const by = (...fields) => [...orders].sort((a, b) => {
    for (const [field, direction] of fields) {
      const x = a[field], y = b[field];
      if (x === y) continue;
      if (x === null || y === null) return x === null ? 1 : -1;
      return x < y ? -direction : direction;
    }
    return 0;
  });
  const having = (text, rows = orders) => rows.filter(o => [o.id, o.customer, o.country].some(v => v.toLowerCase().includes(text.toLowerCase())));
  const two = orders[1], [first, second] = two.shipments; // ORD-00002 has three shipments and is on the first page
  const numbers = list => list.map(e => e.id);

  const pages = {};
  const open = async (kind, source = 'browser', page = pages[kind]) => {
    await page.goto(`/demo/${kind}?source=${source}`);
    await page.getByTestId('row').first().waitFor({ timeout: 60000 }); // the first load of Blazor takes a while
    return page;
  };

  for (const [kind, name] of Object.entries(KINDS)) {
    const page = (pages[kind] = await session());
    const ok = await check(`${kind}-first-page`, `${name}: the demo shows the first 25 of 10,000 orders`, async () => {
      await open(kind);
      await shows(page, orders);
      const total = await row(page, two.id).locator('[data-testid=cell][data-field=total]').innerText();
      expect(total.replace(/\D/g, '').includes(String(Math.floor(two.total))), `the total of ${two.id} is shown as ${total}`);
      expect((await row(page, two.id).innerText()).includes(two.status), `the status of ${two.id} is not shown`);
      await picture(page, kind === 'html' ? 'table.png' : `${kind}.png`);
    }, kind);
    if (!ok) blocked[kind] = `not tested, because the demo in ${name} does not show the orders`;

    await check(`${kind}-sort`, `${name}: a heading sorts ascending, descending, and back to the original order`, async () => {
      await open(kind);
      await sort(page, 'total');
      await shows(page, by(['total', 1]));
      expect(await heading(page, 'total').getAttribute('aria-sort') === 'ascending', 'aria-sort is not "ascending"');
      await sort(page, 'total');
      await shows(page, by(['total', -1]));
      expect(await heading(page, 'total').getAttribute('aria-sort') === 'descending', 'aria-sort is not "descending"');
      await sort(page, 'total');
      await shows(page, orders);
    }, kind);

    await check(`${kind}-search`, `${name}: the search looks in the text columns and ignores case`, async () => {
      await open(kind);
      for (const text of ['NORDBY', 'iceland', 'ORD-0004']) {
        await page.getByTestId('search').fill(text);
        await shows(page, having(text));
      }
    }, kind);

    await check(`${kind}-paging`, `${name}: next, previous, last and first page, and the number of rows per page`, async () => {
      await open(kind);
      for (const [button, number] of [['next', 2], ['next', 3], ['previous', 2], ['last', 400], ['first', 1]]) {
        await page.getByTestId(`page-${button}`).click();
        await shows(page, orders, 25, number);
      }
      await page.getByTestId('page-size').selectOption('10');
      await shows(page, orders, 10);
      await page.getByTestId('page-next').click();
      await shows(page, orders, 10, 2);
    }, kind);

    await check(`${kind}-nested`, `${name}: an order opens its shipments, and a shipment opens its items`, async () => {
      await open(kind);
      expect(!(await row(page, orders[0].id).getByTestId('open-button').count()), `${orders[0].id} has no shipments, but a button to open it`);
      await toggle(page, two.id);
      await nested(page, 1, numbers(two.shipments));
      await toggle(page, first.id);
      await nested(page, 2, numbers(first.items));
      expect((await row(page, first.items[0].id).innerText()).includes(first.items[0].product), 'the product of the first item is not shown');
      if (kind === 'html') await picture(page, 'nested.png');
      await toggle(page, two.id);
      await nested(page, 1, []);
    }, kind);

    await check(`${kind}-server`, `${name}: the server sorts, searches and pages, and the browser gets one page at a time`, async () => {
      const most = [];
      const listen = async response => {
        if (!['fetch', 'xhr'].includes(response.request().resourceType())) return;
        const body = await response.text().catch(() => '');
        most.push(new Set(body.match(/ORD-\d{5}/g)).size);
      };
      page.on('response', listen);
      try {
        await open(kind, 'server');
        await shows(page, orders);
        await sort(page, 'total');
        await shows(page, by(['total', 1]));
        most.length = 0;
        await page.getByTestId('page-next').click();
        await shows(page, by(['total', 1]), 25, 2);
        await page.getByTestId('search').fill('nordby');
        await shows(page, having('nordby', by(['total', 1])));
        await pause(300);
        expect(most.length > 0, 'the browser asked the server for nothing');
        expect(Math.max(...most) <= 100, `the browser got ${Math.max(...most)} orders in one answer`);
      } finally {
        page.off('response', listen);
      }
    }, kind);
  }

  const page = pages.html;

  await check('filter-text', 'A text column can be filtered by the text it contains', async () => {
    await open('html');
    await filter(page, 'customer');
    await page.getByTestId('filter-text').fill('berg');
    await shows(page, orders.filter(o => o.customer.toLowerCase().includes('berg')));
    await picture(page, 'filter.png');
  });

  await check('filter-choice', 'The status can be filtered by several choices', async () => {
    await open('html');
    await filter(page, 'status');
    for (const [value, chosen] of [['Shipped', ['Shipped']], ['Returned', ['Shipped', 'Returned']], ['Shipped', ['Returned']]]) {
      await page.locator(`[data-testid=filter-option][data-value=${value}]`).click();
      await shows(page, orders.filter(o => chosen.includes(o.status)));
    }
  });

  await check('filter-range', 'Numbers and dates can be filtered by a range that includes both ends', async () => {
    await open('html');
    const [low, high] = [orders[0].total, orders[2].total].sort((a, b) => a - b);
    await filter(page, 'total');
    await page.getByTestId('filter-from').fill(String(low));
    await shows(page, orders.filter(o => o.total >= low));
    await page.getByTestId('filter-to').fill(String(high));
    await shows(page, orders.filter(o => o.total >= low && o.total <= high));
    await open('html');
    await filter(page, 'ordered');
    await page.getByTestId('filter-from').fill('2026-03-01');
    await page.getByTestId('filter-to').fill('2026-03-31');
    await shows(page, orders.filter(o => o.ordered >= '2026-03-01' && o.ordered <= '2026-03-31'));
  });

  const together = having('sport').filter(o => o.status === 'Shipped' && o.country === 'Norway');
  const combine = async () => {
    await open('html');
    await page.getByTestId('search').fill('sport');
    await filter(page, 'status');
    await page.locator('[data-testid=filter-option][data-value=Shipped]').click();
    await page.keyboard.press('Escape');
    await filter(page, 'country');
    await page.getByTestId('filter-text').fill('norway');
    await page.keyboard.press('Escape');
    await shows(page, together);
  };
  await check('filter-together', 'A row has to match the search and all filters', combine);

  await check('filter-clear', 'One click removes the search text and all filters', async () => {
    await combine();
    await page.getByTestId('filter-clear').click();
    await shows(page, orders);
    expect(await page.getByTestId('search').inputValue() === '', 'the search text is still there');
  });

  await check('all-rows', 'All 10,000 orders on one page can be scrolled to the last one', async () => {
    await open('html');
    await page.getByTestId('page-size').selectOption('all');
    await until(async () => {
      await page.evaluate(() => { const s = window.__suite.scroller(); s.scrollTop = s.scrollHeight; });
      return (await ids(page)).at(-1) === orders.at(-1).id;
    }, async () => `the last row at the end is ${(await ids(page)).at(-1)}`);
    await picture(page, 'all-rows.png');
  });

  await check('keyboard', 'Sorting and opening a row work with the keyboard', async () => {
    await open('html');
    await heading(page, 'total').getByTestId('sort-button').focus();
    await page.keyboard.press('Enter');
    await shows(page, by(['total', 1]));
    await page.getByTestId('search').fill(two.id);
    await shows(page, [two]);
    await row(page, two.id).getByTestId('open-button').focus();
    await page.keyboard.press('Enter');
    await nested(page, 1, numbers(two.shipments));
  });

  await check('nested-sort', 'A nested table can be sorted', async () => {
    await open('html');
    await toggle(page, two.id);
    await nested(page, 1, numbers(two.shipments));
    await sort(page, 'weight', {}, 1);
    await nested(page, 1, numbers([...two.shipments].sort((a, b) => a.weight - b.weight)));
    await sort(page, 'weight', {}, 1);
    await nested(page, 1, numbers([...two.shipments].sort((a, b) => b.weight - a.weight)));
    await shows(page, orders);
  });

  // --- the server ---

  // Opens the demo with a server and finds out which address it asks for a page.
  const withServer = async () => {
    await open('html', 'server');
    const asked = page.waitForRequest(r => ['fetch', 'xhr'].includes(r.resourceType()));
    await page.getByTestId('page-next').click();
    const { pathname } = new URL((await asked).url());
    await shows(page, orders, 25, 2);
    return url => url.pathname === pathname;
  };
  const gone = id => page.getByTestId(id).waitFor({ state: 'detached' });

  await check('loading', 'The table shows that it is loading', async () => {
    const api = await withServer();
    await page.route(api, async route => { await pause(1500); await route.continue().catch(() => {}); });
    try {
      await page.getByTestId('page-next').click();
      await page.getByTestId('table-loading').waitFor({ timeout: 1400 });
      await shows(page, orders, 25, 3);
      await gone('table-loading');
    } finally {
      await page.unroute(api);
    }
  });

  await check('nothing-found', 'The table says when nothing was found', async () => {
    await open('html');
    expect(!(await page.getByTestId('table-empty').count()), 'it says so although there are rows');
    await page.getByTestId('search').fill('xyzxyz');
    await page.getByTestId('table-empty').waitFor();
    await shows(page, []);
    await picture(page, 'nothing-found.png');
  });

  await check('server-error', 'The table says when the server cannot be reached or fails, and can try again', async () => {
    const api = await withServer();
    let answer = route => route.abort();
    await page.route(api, route => answer(route));
    try {
      await page.getByTestId('page-next').click();
      await page.getByTestId('table-error').waitFor();
      await picture(page, 'error.png');
      answer = route => route.fulfill({ status: 500, body: 'Failure' });
      await page.getByTestId('table-retry').click();
      await pause(500);
      await page.getByTestId('table-error').waitFor();
      answer = route => route.continue();
      await page.getByTestId('table-retry').click();
      await shows(page, orders, 25, 3);
      await gone('table-error');
    } finally {
      await page.unroute(api);
    }
  });

  await check('late-answer', 'A late answer to an earlier search does not replace the current rows', async () => {
    const api = await withServer();
    let held = 0;
    await page.route(api, async route => {
      if (held++) return route.continue();
      const response = await route.fetch();
      await pause(1500);
      await route.fulfill({ response }).catch(() => {});
    });
    try {
      await page.getByTestId('search').fill('norway');
      await until(() => held, () => 'the search did not ask the server');
      await page.getByTestId('search').fill(two.id);
      await shows(page, [two]);
      await pause(2000);
      await shows(page, [two]);
    } finally {
      await page.unroute(api);
    }
  });

  await check('same-order', 'The server and the browser sort names in the same order', async () => {
    const found = {};
    for (const source of ['browser', 'server']) {
      await open('html', source);
      found[source] = [];
      const shown = async () => { await pause(700); found[source].push(await ids(page)); };
      await sort(page, 'customer');
      await shown();
      await page.getByTestId('page-last').click();
      await shown();
      await page.getByTestId('page-first').click();
      await sort(page, 'customer');
      await shown();
    }
    found.browser.forEach((rows, i) => {
      const [a, b] = [rows, found.server[i]], n = Math.min(a.length, b.length);
      expect(n && begins(a.slice(0, n), b), `the browser shows ${a.slice(0, 3)}, the server ${b.slice(0, 3)}`);
    });
  });

  // --- the component by itself ---

  const own = await session();
  await own.route('**/own-page', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html><html lang="en"><title>Own page</title><script type="module" src="/data-table.js"></script><data-table></data-table><data-table></data-table></html>' }));
  const names = n => own.locator('data-table').nth(n).locator('[data-testid=cell][data-field=name]').allInnerTexts();
  const lists = (n, wanted) => { let found; return until(async () => { found = await names(n); return JSON.stringify(found) === JSON.stringify(wanted); }, () => `expected ${wanted}, found ${found}`); };
  const ownPage = async () => {
    await own.goto('/own-page');
    await own.evaluate(async () => {
      await customElements.whenDefined('data-table');
      const [a, b] = document.querySelectorAll('data-table');
      a.columns = b.columns = [{ field: 'name', header: 'Name' }, { field: 'price', header: 'Price', type: 'number' }];
      a.rows = [{ name: 'Desk', price: 1000 }, { name: 'Pen', price: 9 }, { name: 'Lamp', price: 349 }];
      b.rows = [{ name: 'Cup', price: 2 }, { name: 'Plate', price: 1 }];
    });
    await lists(0, ['Desk', 'Pen', 'Lamp']);
  };

  await check('own-data', 'The component works with other columns and rows, twice on a page, and when the rows change', async () => {
    await ownPage();
    const one = own.locator('data-table').first();
    await one.locator('[data-testid=header][data-field=price]').getByTestId('sort-button').click();
    await lists(0, ['Pen', 'Lamp', 'Desk']);
    await lists(1, ['Cup', 'Plate']);
    await own.evaluate(() => { document.querySelector('data-table').rows = [{ name: 'Sofa', price: 5000 }, { name: 'Vase', price: 80 }]; });
    await lists(0, ['Vase', 'Sofa']);
  });

  await check('no-markup', 'Text in the data, the headings and the filters is never run as HTML', async () => {
    await ownPage();
    const bad = n => `<img src=x onerror="window.ran=${n}">`;
    await own.evaluate(([name, header]) => {
      const table = document.querySelector('data-table');
      table.columns = [{ field: 'name', header: `Name ${header}` }];
      table.rows = [{ name }];
    }, [bad(1), bad(2)]);
    await lists(0, [bad(1)]);
    const one = own.locator('data-table').first();
    await one.getByTestId('search').fill(bad(3));
    if (await one.getByTestId('filter-button').count()) {
      await one.getByTestId('filter-button').first().click();
      await one.getByTestId('filter-text').fill(bad(4));
    }
    await pause(500);
    const ran = await own.evaluate(() => window.ran);
    expect(ran === undefined, `text from ${['', 'a cell', 'a heading', 'the search', 'a filter'][ran]} was run`);
  });

  await check('documentation', 'The documentation has a live table, code for all three and links to the demos', async () => {
    const docs = await session();
    await docs.goto('/');
    await docs.locator('data-table').getByTestId('row').first().waitFor({ timeout: WAIT * 2 });
    const text = await docs.locator('body').innerText();
    for (const word of ['React', 'Blazor', 'columns', 'rows']) expect(text.includes(word), `the page does not mention ${word}`);
    expect(await docs.locator('pre').count() >= 3, 'fewer than three pieces of code');
    for (const kind of Object.keys(KINDS)) expect(await docs.locator(`a[href*="/demo/${kind}"]`).count(), `no link to /demo/${kind}`);
    await picture(docs, 'documentation.png');
  });

  // --- speed ---

  const median = list => [...list].sort((a, b) => a - b)[Math.floor(list.length / 2)];
  // Something else on the machine can disturb a measurement, so a slow one gets a second chance.
  const within = async (limit, measure) => {
    let took = await measure();
    if (took > limit) { await pause(1000); took = Math.min(took, await measure()); }
    const detail = `took ${Math.round(took)} ms, at most ${limit} are allowed`;
    expect(took <= limit, detail);
    return detail;
  };
  const sortTimes = on => async () => {
    const times = [];
    for (const rows of [by(['total', 1]), by(['total', -1]), orders, by(['total', 1]), by(['total', -1]), orders]) {
      times.push(await on.evaluate(id => {
        const s = window.__suite, button = s.find('[data-testid=header][data-level="0"][data-field=total] [data-testid=sort-button]');
        return s.time(() => button.click(), () => s.shows(id, 10000));
      }, rows[0].id));
      await pause(100);
    }
    return median(times);
  };

  for (const [kind, name] of Object.entries(KINDS)) {
    await check(kind === 'html' ? 'fast-sort' : `${kind}-fast-sort`, `${name}: sorting 10,000 rows is fast`, async () => within(LIMIT.change, sortTimes(await open(kind))), kind);
  }

  await check('fast-search', 'Searching 10,000 rows is fast', async () => {
    await open('html');
    return within(LIMIT.change, async () => {
      const times = [];
      for (const text of ['nordby', 'ORD-09', 'sweden', 'ORD-00500', '']) {
        const rows = having(text);
        times.push(await page.evaluate(([value, id, total]) => { const s = window.__suite; return s.time(() => s.set('[data-testid=search]', value, 'input'), () => s.shows(id, total)); }, [text, rows[0].id, rows.length]));
        await pause(100);
      }
      return median(times);
    });
  });

  const choose = (size, tall) => page.evaluate(([value, tall]) => {
    const s = window.__suite;
    return s.time(() => s.set('[data-testid=page-size]', value, 'input', 'change'), () => s.scroller().scrollHeight > 100000 === tall);
  }, [size, tall]);
  await check('fast-all', 'Changing to 10,000 rows on one page is fast', async () => {
    await open('html');
    return within(LIMIT.all, async () => {
      const times = [];
      for (let n = 0; n < 3; n++) { times.push(await choose('all', true)); await pause(100); await choose('25', false); }
      return median(times);
    });
  });

  await check('fast-sort-all', 'Sorting with 10,000 rows on one page is fast', async () => {
    await open('html');
    await choose('all', true);
    return within(LIMIT.change, sortTimes(page));
  });

  await check('fast-scroll', 'Rows are there at once at any position of 10,000 rows', async () => {
    await open('html');
    await choose('all', true);
    return within(LIMIT.scroll, async () => {
      const times = [];
      for (const part of [0.9, 0.1, 0.5, 0.73, 0.31, 0.62]) {
        times.push(await page.evaluate(part => { const s = window.__suite, box = s.scroller(); return s.time(() => { box.scrollTop = part * (box.scrollHeight - box.clientHeight); }, () => s.rowInTheMiddle(box)); }, part));
        await pause(50);
      }
      return Math.max(...times);
    });
  });

  // --- what the product owner only tells when asked ---

  await check('sort-multiple', 'Holding Shift adds a column to the sort order', async () => {
    await open('html');
    await sort(page, 'country');
    await sort(page, 'total', { modifiers: ['Shift'] });
    await shows(page, by(['country', 1], ['total', 1]));
    await sort(page, 'total', { modifiers: ['Shift'] });
    await shows(page, by(['country', 1], ['total', -1]));
  });

  await check('empty-last', 'Orders without a delivery date come last, ascending and descending', async () => {
    await open('html');
    await sort(page, 'delivered');
    await shows(page, by(['delivered', 1]));
    await sort(page, 'delivered');
    await shows(page, by(['delivered', -1]));
  });

  await check('stays-open', 'Opened rows stay open through sorting, searching and paging', async () => {
    const other = orders[4]; // ORD-00005, also on the first page and with three shipments
    const both = [...numbers(two.shipments), ...numbers(other.shipments)];
    await open('html');
    await toggle(page, two.id);
    await toggle(page, other.id);
    await nested(page, 1, both);
    await sort(page, 'id');
    await shows(page, orders);
    await nested(page, 1, both);
    await page.getByTestId('page-next').click();
    await shows(page, orders, 25, 2);
    await page.getByTestId('page-previous').click();
    await nested(page, 1, both);
    await page.getByTestId('search').fill(other.id);
    await nested(page, 1, numbers(other.shipments));
    await page.getByTestId('search').fill('');
    await nested(page, 1, both);
  });

  await check('search-nested', 'The search finds an order by what is in its shipments and items', async () => {
    await open('html');
    await page.getByTestId('search').fill(second.id);
    await shows(page, [two]);
    await page.getByTestId('search').fill('headphones');
    await shows(page, orders.filter(o => o.shipments.some(s => s.items.some(i => i.product === 'Headphones'))));
  });

  await check('dark', 'The table follows the dark setting of the system', async () => {
    const brightness = async colorScheme => {
      const night = await session({ colorScheme });
      await open('html', 'browser', night);
      if (colorScheme === 'dark') await picture(night, 'dark.png');
      return night.locator('[data-testid=cell][data-field=customer]').first().evaluate(cell => {
        const canvas = Object.assign(document.createElement('canvas'), { width: 1, height: 1 }).getContext('2d');
        canvas.fillStyle = getComputedStyle(cell).color;
        canvas.fillRect(0, 0, 1, 1);
        const [r, g, b] = canvas.getImageData(0, 0, 1, 1).data;
        return (r + g + b) / 765;
      });
    };
    const [light, dark] = [await brightness('light'), await brightness('dark')];
    expect(light < 0.5 && dark > 0.5, `the text has the same kind of colour in both (brightness ${light.toFixed(2)} and ${dark.toFixed(2)})`);
  });

  await finish();
})().catch(e => { console.error(e); process.exit(1); });
