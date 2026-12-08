<?php

/**
 * Private fork smoke: checks actual MediaWiki 1.43 service wiring and
 * ResourceLoader registration with the public farm's pinned extensions.
 *
 * @coversNothing
 * @group MinervaNeue
 */
class PrivateFarmMinervaTest extends MediaWikiIntegrationTestCase {
	public function testMediaWikiVersionAndExtensions(): void {
		$this->assertStringStartsWith( '1.43.', MW_VERSION );

		$registry = \MediaWiki\Registration\ExtensionRegistry::getInstance();
		foreach ( [
			'MinervaNeue',
			'MobileFrontend',
			'VisualEditor',
			'PageForms Wikidebates',
		] as $extension ) {
			$this->assertTrue( $registry->isLoaded( $extension ), "$extension must be loaded" );
		}
		if ( $this->usesIntegratedEditorProvider() ) {
			$this->assertFalse( $registry->isLoaded( 'VEForAll' ),
				'The retired extension must not be loaded with the integrated provider' );
			$this->assertTrue( PFVisualEditorIntegration::isActive() );
		} else {
			$this->assertTrue( $registry->isLoaded( 'VEForAll' ),
				'Old Farm snapshots require the standalone provider' );
		}
	}

	private function usesIntegratedEditorProvider(): bool {
		return is_file(
			MW_INSTALL_PATH . '/extensions/PageFormsWikidebates/veforall/resource-modules.json'
		);
	}

	public function testMinervaSkinCanBeInstantiatedWithPinnedServices(): void {
		$services = \MediaWiki\MediaWikiServices::getInstance();
		$skin = $services->getSkinFactory()->makeSkin( 'minerva' );

		$this->assertInstanceOf( \MediaWiki\Minerva\Skins\SkinMinerva::class, $skin );
		$this->assertSame( 'minerva', $skin->getSkinName() );
	}

	public function testMinervaAndEditorsRegisterResourceLoaderModules(): void {
		$loader = \MediaWiki\MediaWikiServices::getInstance()->getResourceLoader();
		foreach ( [
			'skins.minerva.base.styles',
			'skins.minerva.scripts',
			'ext.visualEditor.core.mobile',
			'ext.veforall.core',
			'ext.veforall.core.mobile',
			'ext.veforall.mobileToolbar',
			'ext.pageforms.editstate',
		] as $name ) {
			$this->assertNotNull( $loader->getModule( $name ), "$name must resolve" );
		}
	}

	public function testRequiredMobileStylesAndRemovedDependency(): void {
		$this->assertFileExists(
			MW_INSTALL_PATH . '/skins/MinervaNeue/skinStyles/ext.visualEditor.core.mobile.less'
		);
		$provider = $this->usesIntegratedEditorProvider() ?
			'PageFormsWikidebates/veforall' : 'VEForAll';
		$this->assertFileExists(
			MW_INSTALL_PATH . '/extensions/' . $provider . '/resources/mobileToolbarFix.css'
		);
		$this->assertDirectoryDoesNotExist(
			MW_INSTALL_PATH . '/extensions/VEForAllMobileDeps'
		);
	}
}
