'use strict';

const fs = require( 'fs' );
const path = require( 'path' );

const styles = fs.readFileSync(
	path.join( __dirname, '../../../resources/skins.minerva.base.styles/common.less' ),
	'utf8'
);

describe( 'Minerva VisualEditor and OOUI styles', () => {
	it( 'does not override toolbar menus and widgets globally', () => {
		expect( styles ).not.toContain( '/* VEToolbar */' );
		expect( styles ).not.toMatch( /\.oo-ui-widget\.oo-ui-toolGroup\.oo-ui-indicatorElement\.oo-ui-popupToolGroup/ );
		expect( styles ).not.toMatch( /\.ve-ui-targetToolbar-mobile\s+\.oo-ui-toolbar-tools\s*\{/ );
		expect( styles ).not.toMatch( /\.oo-ui-toolGroup-tools\.oo-ui-barToolGroup-tools\.oo-ui-toolGroup-enabled-tools\s*\{/ );
		expect( styles ).not.toMatch( /\.oo-ui-widget-disabled\s*\{/ );
		expect( styles ).not.toMatch( /\.oo-ui-toolbar-after\s*\{/ );
	} );

	it( 'preserves existing editor field sizing and focus rules', () => {
		expect( styles ).toMatch( /\.ve-init-mw-target-surface\s*>\s*\.ve-ce-surface\s+\.ve-ce-attachedRootNode\s*\{/ );
		expect( styles ).toMatch( /\.ve-ce-branchNode:focus\s*\{/ );
		expect( styles ).toMatch( /\.visualeditor\s*\{/ );
	} );
} );
