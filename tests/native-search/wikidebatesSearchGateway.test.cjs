const { test } = require( 'node:test' );
const assert = require( 'node:assert/strict' );
const adapt = require( '../../resources/skins.minerva.scripts/wikidebatesSearchGateway.js' );
class Gateway {
	constructor( api ) { this.api = api; this.searchNamespace = 0; }
	search( q ) { return { native: q, cached: this.isCached( q ) }; }
	isCached() { return true; }
	_getPage( q, p ) { return { q, p }; }
}
function configure( extra = {}, state = 'ready', client = {} ) {
	const values = { wgWikidebatesNativeSearchEnabled: true, wgMFSearchGenerator: { name: 'prefixsearch' }, ...extra };
	global.mw = { config: { get: ( key ) => values[ key ] }, loader: { getState: () => state, require: () => client } };
}
test( 'disabled, remote and non-prefix gateway unchanged', () => {
	for ( const extra of [ { wgWikidebatesNativeSearchEnabled: false }, { wgMFScriptPath: '/elsewhere' }, { wgMFSearchGenerator: { name: 'search' } } ] ) {
		configure( extra );
		assert.equal( adapt( Gateway ), Gateway );
	}
} );
test( 'missing module or unsupported query preserves native cache and search', () => {
	configure( {}, 'loading' );
	const gateway = new ( adapt( Gateway ) )( {} );
	assert.equal( gateway.isCached( 'nucl' ), true );
	assert.deepEqual( gateway.search( 'nucl' ), { native: 'nucl', cached: true } );
	configure( {}, 'ready', { supports: () => false } );
	assert.deepEqual( gateway.search( 'intitle:nucl' ), { native: 'intitle:nucl', cached: true } );
} );
test( 'shared adapter delegates to the original gateway and Page parser', () => {
	const api = {};
	configure( {}, 'ready', { supports: () => true, mobile( q, actualApi, fallback, getPage ) {
		assert.equal( actualApi, api );
		assert.deepEqual( fallback(), { native: q, cached: true } );
		assert.deepEqual( getPage( q, { pageid: 1 } ), { q, p: { pageid: 1 } } );
		return { grouped: q };
	} } );
	const gateway = new ( adapt( Gateway ) )( api );
	assert.equal( gateway.isCached( 'nucl' ), false );
	assert.deepEqual( gateway.search( 'nucl' ), { grouped: 'nucl' } );
	assert.equal( gateway.isCached( 'nucl' ), false );
	gateway.searchNamespace = 1;
	assert.deepEqual( gateway.search( 'nucl' ), { native: 'nucl', cached: true } );
} );
