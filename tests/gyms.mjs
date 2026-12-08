// Gyms aus data/gyms.json und DTV-Hervorhebung (Chromium + WebKit, iPhone-Größe).
// Vorher: python3 -m http.server 8765 -d site
import { createRequire } from 'module';
const { webkit, chromium } = createRequire(process.env.PW_FROM || '/Users/tugrulcinkaya/Projects/fashion-id/package.json')('playwright');
const URL = process.env.URL || 'http://127.0.0.1:8765/', OUT = process.env.OUT || '/tmp';
let fails = 0; const ok = (c, m) => { console.log((c ? '✓ ' : '✗ ') + m); if(!c) fails++; };
for (const [name, bt] of [['chromium', chromium], ['webkit', webkit]]) {
  const b = await bt.launch(); const ctx = await b.newContext({viewport:{width:393,height:852},deviceScaleFactor:2,isMobile:true,hasTouch:true,locale:'de-DE'});
  const p = await ctx.newPage(); const errs = []; p.on('pageerror', e => errs.push(e.message));
  for (const city of ['krabi', 'pattaya']) {
    await p.goto(URL); await p.waitForSelector('.card,.provs button', {timeout: 20000});
    if(await p.evaluate(c => CITY !== c, city)){ await p.evaluate(c => loadCity(c), city); await p.waitForFunction(c => CITY === c && document.querySelector('.card'), city); }
    const s = await p.evaluate(() => { const ls = DATA.listings.filter(l => l.lat != null);
      return {gyms: GYMS.length, dtvAll: GYMS.filter(g => g.dtv).length, n: ls.length, withGym: ls.filter(l => l.dist?.['Muay Thai']).length, withDtv: ls.filter(l => l.dist?.DTV).length,
        fromOv: ls.filter(l => l.dist?.['Muay Thai']?.road === false).length, med: (a => a.sort((x, y) => x - y)[a.length >> 1])(ls.filter(l => l.dist?.DTV).map(l => l.dist.DTV.km)),
        ex: ls.find(l => l.dist?.DTV)?.dist.DTV, chips: document.querySelectorAll('.card .dchip.dtv').length, cards: document.querySelectorAll('.card').length}; });
    ok(s.gyms > 1000 && s.dtvAll > 30, `${name} ${city}: ${s.gyms} Gyms geladen, davon ${s.dtvAll} mit DTV`);
    ok(s.withGym === s.n, `${name} ${city}: ${s.withGym} von ${s.n} Inseraten mit Weg zum Gym, bei ${s.fromOv} ist ein ergänztes Gym näher als das bisherige`);
    ok(s.withDtv > 0 && s.chips > 0, `${name} ${city}: ${s.withDtv} Inserate mit DTV-Gym in Reichweite (Median ${s.med} km, z. B. ${s.ex?.name}), ${s.chips} goldene Marken auf ${s.cards} Karten`);
    // Sortierung
    await p.selectOption('#fSort', 'dtv').catch(async () => { await p.evaluate(() => { const s = document.querySelector('select option[value="dtv"]').parentElement; s.value = 'dtv'; s.dispatchEvent(new Event('change', {bubbles: true})); }); }); await p.waitForTimeout(400);
    const so = await p.evaluate(() => listRows.slice(0, 20).map(l => l.dist?.DTV?.km ?? 999)); ok(so.every((x, i) => !i || so[i-1] <= x), `${name} ${city}: Sortierung „Nähe Muay Thai mit DTV“ aufsteigend (${so[0]} bis ${so[19]} km)`);
    // Inserat
    await p.waitForTimeout(1500); await p.click('.card .body'); await p.waitForSelector('#detail:not([hidden]) dl');
    const d = await p.evaluate(() => { const dt = [...document.querySelectorAll('#detail dt')].find(x => /mit DTV/.test(x.textContent)); const dd = dt?.nextElementSibling;
      return {row: dd?.textContent.replace(/\s+/g, ' '), links: [...(dd?.querySelectorAll('a') || [])].map(a => a.textContent.trim() + ' ' + a.href.slice(0, 60))}; });
    ok(d.row && d.links.length === 2 && /google/.test(d.links[0]) && /Seite zum DTV/.test(d.links[1]), `${name} ${city}: Inserat nennt „${d.row}“ mit ${d.links.join(' und ')}`);
    await p.screenshot({path: `${OUT}/gyms-${city}-detail-${name}.png`});
    await p.evaluate(() => { history.back(); }); await p.waitForFunction(() => document.querySelector('#detail').hidden);
    await p.screenshot({path: `${OUT}/gyms-${city}-list-${name}.png`});
    // Karte
    await p.click('#tabMap'); await p.waitForSelector('.poi', {timeout: 15000}); await p.waitForTimeout(800);
    const m = await p.evaluate(() => { const ps = poisForMap(); return {all: ps.filter(x => x.cat === 'Muay Thai').length, osm: (DATA.pois || []).filter(x => x.cat === 'Muay Thai').length, dtv: ps.filter(x => x.dtv).length, dom: document.querySelectorAll('.poi.dtv').length}; });
    ok(m.all > m.osm && m.dtv > 0, `${name} ${city}: Karte mit ${m.all} Gyms (bisher ${m.osm}), davon ${m.dtv} mit DTV`);
    await p.evaluate(() => { const x = poisForMap().find(x => x.dtv); map.setView([x.lat, x.lng], 16, {animate: false}); });
    await p.waitForTimeout(900); await p.evaluate(() => { let hit; poiLayers['Muay Thai'].eachLayer(l => { if(!hit && /class="dtvtag"/.test(l.getPopup().getContent())) hit = l; }); hit.openPopup(); });
    await p.waitForSelector('.leaflet-popup-content');
    const pop = await p.evaluate(() => document.querySelector('.leaflet-popup-content').innerText.replace(/\s+/g, ' ')); ok(/DTV/.test(pop) && /Seite zum DTV/.test(pop), `${name} ${city}: Hinweis am Gym „${pop.slice(0, 150)}“`);
    await p.screenshot({path: `${OUT}/gyms-${city}-map-${name}.png`});
    await p.evaluate(() => { map.closePopup(); const s = document.querySelector('select option[value="dtv"]').parentElement; s.value = 'price'; s.dispatchEvent(new Event('change', {bubbles: true})); }); await p.click('#tabList');
  }
  ok(!errs.length, `${name}: keine Skriptfehler ${JSON.stringify(errs.slice(0, 3))}`);
  await b.close();
}
console.log(fails ? `${fails} FEHLER` : 'ALLES GRÜN'); process.exit(fails ? 1 : 0);
