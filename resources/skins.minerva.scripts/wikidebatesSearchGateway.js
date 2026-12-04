/**
 * Keep MobileFrontend's SearchOverlay and Page rendering. Only adapt its gateway.
 *
 * @param {Function} SearchGateway
 * @return {Function}
 */
module.exports = function ( SearchGateway ) {
	const generator = mw.config.get( 'wgMFSearchGenerator' );
	if ( mw.config.get( 'wgWikidebatesNativeSearchEnabled' ) !== true ||
		mw.config.get( 'wgMFScriptPath' ) || !generator || generator.name !== 'prefixsearch' ) {
		return SearchGateway;
	}
	const moduleName = 'ext.wikidebates.nativeSearch.client';
	return class extends SearchGateway {
		getGroupedClient( query ) {
			if ( this.searchNamespace === 0 && mw.loader.getState( moduleName ) === 'ready' ) {
				try {
					const client = mw.loader.require( moduleName );
					return client.supports( query ) ? client : null;
				} catch ( e ) {
					// The native gateway remains available during rolling deployments.
				}
			}
			return null;
		}

		isCached( query ) {
			// Grouped results are not kept in the native session cache.
			return !this.usingNativeSearch && this.getGroupedClient( query ) ? false : super.isCached( query );
		}

		nativeSearch( query ) {
			// The original search() itself calls isCached().
			this.usingNativeSearch = true;
			try {
				return super.search( query );
			} finally {
				this.usingNativeSearch = false;
			}
		}

		search( query ) {
			const client = this.getGroupedClient( query );
			if ( client ) {
				try {
					return client.mobile( query, this.api, () => this.nativeSearch( query ),
						( term, page ) => this._getPage( term, page ) );
				} catch ( e ) {
					// Synchronous adapter errors must not break the overlay.
				}
			}
			return this.nativeSearch( query );
		}
	};
};
