'use strict';

const fs = require( 'node:fs' );
const path = require( 'node:path' );
const crypto = require( 'node:crypto' );
const MAX = 4 * 1024 * 1024;
const names = new Set( [ 'cf_clearance', '_ga', '_ga_ZGW94VWYWN' ] );
const keys = new Set( [ 'action', 'page', 'useskin', 'uselang', 'format', 'formatversion',
	'maxlag', 'requestid', 'errorformat', 'errorlang', 'errorsuselocal', 'origin' ] );
let first = null;
let reference = null;
let observed = 0;

function validURL( raw ) {
	const url = new URL( raw );
	const params = Array.from( url.searchParams.keys() );
	return /^https:\/\/(?:fr|en)\.wikidebates\.org$/.test( url.origin ) &&
		url.pathname === '/w/api.php' && !url.username && !url.password && !url.hash &&
		new Set( params ).size === params.length && params.every( key => keys.has( key ) ) &&
		url.searchParams.get( 'action' ) === 'wikidebatesreading' &&
		!!url.searchParams.get( 'page' ) && url.searchParams.get( 'format' ) === 'json' &&
		( !url.searchParams.has( 'origin' ) || url.searchParams.get( 'origin' ) === url.origin ) ? url : null;
}

function cookieMatch( header ) {
	if ( typeof header !== 'string' || !header || header.length > 8192 ) return false;
	const seen = new Set();
	for ( const pair of header.split( ';' ) ) {
		const match = /^([A-Za-z0-9_]+)=[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]+$/.exec( pair.trim() );
		if ( !match || !names.has( match[1] ) || seen.has( match[1] ) ) return false;
		seen.add( match[1] );
	}
	return seen.size > 0;
}

function decode( body ) {
	if ( !Buffer.isBuffer( body ) || body.length > MAX ) return null;
	try {
		const data = JSON.parse( body.toString( 'utf8' ) )?.wikidebatesreading;
		if ( !data || ![ 'parser', 'fragment-cache', 'minerva-file', 'vector-file' ].includes( data.source ) ||
			!Number.isSafeInteger( data.pageid ) || data.pageid < 1 ||
			!Number.isSafeInteger( data.revid ) || data.revid < 1 || typeof data.html !== 'string' || !data.html ) return null;
		return { source: data.source, pageid: data.pageid, revid: data.revid,
			digest: crypto.createHash( 'sha256' ).update( data.html ).digest( 'hex' ) };
	} catch ( _ ) { return null; }
}

function same( left, right ) {
	return !!left && !!right && left.pageid === right.pageid && left.revid === right.revid;
}

// An ordinary public API request, from a separate credential-free client.
// Never copy cookies, spoof proxy headers, follow a redirect, or retry a challenge.
async function publicRead( url, target ) {
	try {
		const response = await fetch( url, { redirect: 'manual', signal: AbortSignal.timeout( 15000 ),
			headers: { Accept: 'application/json', 'User-Agent': 'Wikidebates-Reading-Canary/1.0' } } );
		const result = { status: response.status, source: null, sameRevision: false };
		if ( response.status !== 200 || response.headers.get( 'cf-mitigated' ) === 'challenge' ||
			!/^application\/json(?:\s*;|$)/i.test( response.headers.get( 'content-type' ) || '' ) ) {
			await response.body?.cancel();
			return { result, data: null };
		}
		const reader = response.body.getReader();
		const chunks = [];
		let size = 0;
		while ( true ) {
			const { value, done } = await reader.read();
			if ( done ) break;
			size += value.length;
			if ( size > MAX ) { await reader.cancel(); return { result, data: null }; }
			chunks.push( Buffer.from( value ) );
		}
		const data = decode( Buffer.concat( chunks ) );
		result.source = data?.source ?? null;
		result.sameRevision = same( target, data );
		return { result, data: result.sameRevision ? data : null };
	} catch ( _ ) { return { result: { status: null, source: null, sameRevision: false }, data: null }; }
}

async function observe( request, row, source, policy ) {
	if ( row.window !== 'click-to-ready' || row.status !== 200 || row.method !== 'GET' ||
		row.redirected || !row.finished || row.failed ) return null;
	observed++;
	if ( observed > 3 ) return null;
	try {
		const url = validURL( request.url() );
		const headers = await request.allHeaders();
		const approved = cookieMatch( headers.cookie );
		// Fresh, anonymous private test contexts only. Never retain a value.
		const cookieNames = ( headers.cookie || '' ).split( ';' ).map( pair => {
			const eq = pair.indexOf( '=' );
			return eq > 0 ? pair.slice( 0, eq ).trim() : '';
		} ).filter( Boolean );
		const chronologyCookie = cookieNames.includes( 'cpPosIndex' );
		const otherUnknownCount = cookieNames.filter( name => !names.has( name ) && name !== 'cpPosIndex' ).length;
		const safe = !!url && approved && policy?.authorizationPresent === false &&
			policy?.rangePresent === false && policy?.cacheControlVeto === false && policy?.unexpectedQuery === false;
		const response = await request.response();
		if ( !response || ( await request.sizes() ).responseBodySize > MAX ) return { valid: false };
		const data = decode( await response.body() );
		if ( !data || data.source !== source ) return { valid: false };
		const report = { valid: true, pageid: data.pageid, approvedCookiesOnly: approved, source, sameRevision: null };
		report.cookieCount = cookieNames.length;
		report.chronologyCookie = chronologyCookie;
		report.otherUnknownCount = otherUnknownCount;
		report.apiMs = Number.isFinite( row.requestStart ) && Number.isFinite( row.responseEnd ) && row.responseEnd >= row.requestStart ? Math.round( row.responseEnd - row.requestStart ) : null;
		if ( observed === 1 ) {
			first = data;
			report.publicReads = [];
			if ( false && safe && source === 'parser' ) {
				const one = await publicRead( url, data );
				report.publicReads.push( one.result );
				if ( one.data?.source === 'fragment-cache' ) reference = one.data;
				// A second ordinary request tests a fill, not a retry of an error.
				if ( one.data?.source === 'parser' ) {
					const two = await publicRead( url, data );
					report.publicReads.push( two.result );
					if ( two.data?.source === 'fragment-cache' ) reference = two.data;
				}
			} else if ( safe && source === 'fragment-cache' ) {
				reference = data;
			}
		} else {
			report.sameRevision = same( first, data );
			report.sameCachedBytes = reference && same( reference, data ) && source === 'fragment-cache' ?
				reference.digest === data.digest : null;
		}
		return report;
	} catch ( _ ) { return { valid: false }; }
}

module.exports = { observe };

async function main() {
	const [ root, language, skin ] = process.argv.slice( 2 );
	if ( ![ 'fr', 'en' ].includes( language ) || ![ 'vector', 'minerva' ].includes( skin ) ) throw new Error( 'Invalid fixed test matrix' );
	const helper = path.join( root, 'maintenance/pagePerformanceInteractionPhases.cjs' );
	const original = fs.readFileSync( helper, 'utf8' );
	const probe = path.join( root, 'maintenance/probePagePerformance.cjs' );
	const originalProbe = fs.readFileSync( probe, 'utf8' );
	const pause = 'if(round<options.rounds)await new Promise(resolve=>setTimeout(resolve,1500));';
	if ( originalProbe.split( pause ).length !== 2 ) throw new Error( 'Unexpected exact probe pause' );
	const marker = "reading.push( { ...row, source: await observeReadingSource( request, row ),\n\t\t\t\trequestPolicy: await observeReadingPolicy( request, row, clock.cookiePrefix ) } );";
	if ( original.split( marker ).length !== 2 ) throw new Error( 'Unexpected exact probe helper' );
	const patch = [
		'const source = await observeReadingSource( request, row );',
		'const requestPolicy = await observeReadingPolicy( request, row, clock.cookiePrefix );',
		'const canary = await require( ' + JSON.stringify( __filename ) + ' ).observe( request, row, source, requestPolicy );',
		'reading.push( { ...row, source, requestPolicy, canary } );'
	].join( '\n\t\t\t' );
	fs.writeFileSync( helper, original.replace( marker, patch ) );
	try {
		// The only behavioural change is an ordinary pause between navigations.
		// No cookie deletion, simulated clock, forced expiry or header manipulation.
		fs.writeFileSync( probe, originalProbe.replace( pause, 'if(round<options.rounds)await new Promise(resolve=>setTimeout(resolve,round===2?12000:1500));' ) );
		const { run, parseOptions } = require( probe );
		const url = language === 'fr' ? 'https://fr.wikidebates.org/wiki/Dieu_existe-t-il_%3F' :
			'https://en.wikidebates.org/wiki/Does_God_exist%3F';
		const report = await run( parseOptions( [ '--url=' + url, '--skin=' + skin, '--rounds=3',
			'--cache=sequence', '--interaction=argument', '--interaction-phases=yes' ] ) );
		const rows = report.samples.map( s => ( { round: s.round, status: s.interaction.status, readyMs: Number.isFinite( s.interaction.metrics?.readyMs ) ? Math.round( s.interaction.metrics.readyMs ) : null,
			reading: s.interactionPhases.reading.filter( r => r.window === 'click-to-ready' ).map( r => r.canary ) } ) );
		console.log( 'WD_REPLAY_CANARY ' + JSON.stringify( { language, skin, rows } ) );
		if ( rows.length !== 3 || rows.some( r => r.status !== 'ready' || r.reading.length !== 1 || !r.reading[0]?.valid ) ) process.exitCode = 1;
	} finally { fs.writeFileSync( helper, original ); fs.writeFileSync( probe, originalProbe ); }
}

if ( require.main === module ) main().catch( () => { console.error( 'Bounded canary failed; no retry' ); process.exitCode = 1; } );
