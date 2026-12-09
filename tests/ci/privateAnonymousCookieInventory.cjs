'use strict';

// Private one-shot audit, exclusively on a newly created anonymous browser.
// Never print or persist cookie values, request headers, pages, URLs or IDs.
// Do not modify the cookie jar, network policy or page script.
const { chromium, devices } = require( process.argv[2] + '/tests/node_modules/playwright-core' );

async function main() {
	const browser = await chromium.launch( { headless: true } );
	try {
		const context = await browser.newContext( devices[ 'Pixel 7' ] );
		const page = await context.newPage();
		const names = new Map();
		let total = 0;
		const pending = [];
		page.on( 'request', request => {
			const url = new URL( request.url() );
			if ( url.origin !== 'https://fr.wikidebates.org' ||
				!url.pathname.endsWith( '/api.php' ) ||
				url.searchParams.get( 'action' ) !== 'wikidebatesreading' ||
				request.method() !== 'GET' || total >= 2 ) return;
			total++;
			pending.push( ( async () => {
				const headers = await request.allHeaders();
				const raw = headers.cookie || '';
				if ( raw.length > 32768 ) throw new Error( 'Cookie inventory exceeded bound' );
				for ( const pair of raw.split( ';' ) ) {
					if ( !pair.trim() ) continue;
					const at = pair.indexOf( '=' );
					const name = at > 0 ? pair.slice( 0, at ).trim() : '';
					const label = /^[A-Za-z0-9_.-]{1,80}$/.test( name ) ? name : '[unclassified-name]';
					names.set( label, ( names.get( label ) || 0 ) + 1 );
				}
			} )() );
		} );
		const response = await page.goto( 'https://fr.wikidebates.org/wiki/Dieu_existe-t-il_%3F',
			{ waitUntil: 'domcontentloaded', timeout: 30000 } );
		if ( !response?.ok() || new URL( page.url() ).origin !== 'https://fr.wikidebates.org' ) {
			throw new Error( 'Unverified navigation' );
		}
		await page.waitForFunction( () => !!window.mw?.loader && !!document.querySelector( '.argument-title a[href]' ),
			{ timeout: 20000 } );
		// Record names from the ordinary fresh browser jar, even if a reading
		// link is unavailable. Cookie objects and values never leave this scope.
		const jar = await context.cookies( [ 'https://fr.wikidebates.org/w/api.php' ] );
		const inventory = jar.map( item => ( {
			name: /^[A-Za-z0-9_.-]{1,80}$/.test( item.name ) ? item.name : '[unclassified-name]',
			httpOnly: item.httpOnly,
			secure: item.secure,
			sameSite: item.sameSite
		} ) );
		console.log( 'WD_PRIVATE_ANONYMOUS_COOKIE_JAR ' + JSON.stringify( inventory ) );
		// Use a normal visible argument link, opening its containing section
		// only if necessary. No forced clicks, direct API request or retry.
		const links = page.locator( '.argument-title a[href]' );
		let target = null;
		for ( let i = 0; i < Math.min( await links.count(), 30 ); i++ ) {
			const link = links.nth( i );
			if ( await link.isVisible() ) { target = link; break; }
		}
		if ( target ) {
			await target.tap( { timeout: 10000 } );
			await page.waitForTimeout( 1800 );
		}
		await Promise.all( pending );
		console.log( 'WD_PRIVATE_ANONYMOUS_READING_COOKIES ' +
			JSON.stringify( { requests: total, names: Array.from( names, ( [ name, count ] ) => ( { name, count } ) ) } ) );
		await context.close();
	} finally {
		await browser.close();
	}
}

main().catch( () => {
	// Playwright exceptions can include a URL or page details.
	console.error( 'Private anonymous cookie inventory incomplete' );
	process.exitCode = 1;
} );
