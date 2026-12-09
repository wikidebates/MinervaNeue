'use strict';
const fs = require( 'node:fs' );
const path = process.argv[2] + '/maintenance/pagePerformanceInteractionPhases.cjs';
let source = fs.readFileSync( path, 'utf8' );
const needle = 'return { prefixKnown, counts };';
if ( source.split( needle ).length !== 2 ) throw new Error( 'Unexpected diagnostic helper' );
source = source.replace( needle, [
	'const externalNames = {};',
	'let unclassified = 0;',
	'for ( const pair of header.split( ";" ) ) {',
	'\tif ( !pair.trim() ) continue;',
	'\tconst eq = pair.indexOf( "=" );',
	'\tconst name = eq > 0 ? pair.slice( 0, eq ).trim() : "";',
	'\tif ( /^(?:cf_clearance|_ga|_ga_[A-Z0-9]{1,32})$/.test( name ) ) {',
	'\t\texternalNames[name] = ( externalNames[name] || 0 ) + 1;',
	'\t} else { unclassified++; }',
	'}',
	'return { prefixKnown, counts, externalNames, unclassified };'
].join( '\n\t' ) );
fs.writeFileSync( path, source );
