"""
Bug condition exploration test for payment gateway abstraction.

**Validates: Requirements 1.1, 1.3, 1.4, 1.5, 1.6**

This test demonstrates the bug condition where PaymentService depends on concrete
adapter implementations instead of abstract interfaces. This test is EXPECTED TO FAIL
on unfixed code - failure confirms the bug exists.

When the fix is implemented, this same test will PASS, confirming the expected behavior.
"""

import inspect

import pytest


class TestBugCondition:
    """
    Bug Condition Exploration: Concrete Type Dependencies
    
    These tests demonstrate that PaymentService depends on concrete adapter types
    instead of abstract interfaces, violating the Dependency Inversion Principle.
    
    EXPECTED OUTCOME ON UNFIXED CODE: Tests FAIL (proving bug exists)
    EXPECTED OUTCOME ON FIXED CODE: Tests PASS (proving bug is fixed)
    """
    
    def test_payment_service_init_signature_uses_concrete_types(self):
        """
        Test that PaymentService.__init__ accepts abstract interface.
        
        On UNFIXED code: This test will FAIL because only concrete types are accepted
        On FIXED code: This test will PASS because abstract interface is accepted
        
        Note: Backward-compatible concrete parameters may still exist for migration.
        """
        # Import lazily to avoid SQLAlchemy metadata conflict
        from sootak.modules.billing.application.payment_service import PaymentService
        
        # Get the __init__ signature
        sig = inspect.signature(PaymentService.__init__)
        params = sig.parameters
        
        # Check if payment_gateways parameter exists (abstract interface approach)
        has_abstract_gateways_param = 'payment_gateways' in params
        
        # EXPECTED BEHAVIOR: Service accepts abstract interface
        # This assertion will FAIL on unfixed code (proving bug exists)
        # This assertion will PASS on fixed code (proving bug is fixed)
        assert has_abstract_gateways_param, (
            "PaymentService.__init__ should accept payment_gateways parameter "
            "with abstract PaymentGatewayPort interface."
        )
    
    def test_payment_gateway_port_protocol_exists(self):
        """
        Test that PaymentGatewayPort abstract protocol exists.
        
        On UNFIXED code: This test will FAIL because the protocol doesn't exist yet
        On FIXED code: This test will PASS because the protocol exists
        """
        # Try to import PaymentGatewayPort protocol
        # On unfixed code, this import will fail
        # On fixed code, this import will succeed
        try:
            from sootak.modules.billing.domain.ports import PaymentGatewayPort
            protocol_exists = True
        except (ImportError, ModuleNotFoundError):
            protocol_exists = False
        
        # This assertion will FAIL on unfixed code (proving bug exists)
        # This assertion will PASS on fixed code (proving bug is fixed)
        assert protocol_exists, (
            "PaymentGatewayPort protocol should exist in "
            "sootak.modules.billing.domain.ports module"
        )
    
    def test_adapters_implement_common_protocol(self):
        """
        Test that payment adapters implement a common protocol.
        
        On UNFIXED code: This test will FAIL because adapters don't implement common protocol
        On FIXED code: This test will PASS because adapters implement PaymentGatewayPort
        """
        # Import adapters lazily
        from sootak.modules.billing.infrastructure.payment_adapters import (
            BaleWalletAdapter,
            ZarinpalAdapter,
        )
        
        # Try to import PaymentGatewayPort protocol
        try:
            from sootak.modules.billing.domain.ports import PaymentGatewayPort
            
            # Check if adapters implement the protocol
            # On fixed code, adapters should have the required methods
            zarinpal_implements = all([
                hasattr(ZarinpalAdapter, 'initiate_payment'),
                hasattr(ZarinpalAdapter, 'verify_payment'),
                hasattr(ZarinpalAdapter, 'get_gateway_name'),
            ])
            
            bale_implements = all([
                hasattr(BaleWalletAdapter, 'initiate_payment'),
                hasattr(BaleWalletAdapter, 'verify_payment'),
                hasattr(BaleWalletAdapter, 'get_gateway_name'),
            ])
            
            # This assertion will FAIL on unfixed code (proving bug exists)
            # This assertion will PASS on fixed code (proving bug is fixed)
            assert zarinpal_implements, (
                "ZarinpalAdapter should implement PaymentGatewayPort protocol methods"
            )
            assert bale_implements, (
                "BaleWalletAdapter should implement PaymentGatewayPort protocol methods"
            )
            
        except (ImportError, ModuleNotFoundError):
            # Protocol doesn't exist yet - this is the bug condition
            pytest.fail(
                "PaymentGatewayPort protocol doesn't exist. "
                "Adapters cannot implement a non-existent protocol."
            )
    
    def test_mock_injection_without_concrete_inheritance(self):
        """
        Test that mock adapters can be injected without inheriting from concrete classes.
        
        On UNFIXED code: This test will FAIL because PaymentService expects concrete types
        On FIXED code: This test will PASS because PaymentService accepts abstract interface
        """
        # Import lazily
        from sootak.modules.billing.application.payment_service import PaymentService
        
        # Try to create a mock adapter that implements the protocol
        # without inheriting from concrete adapter classes
        try:
            from sootak.modules.billing.domain.ports import PaymentGatewayPort
            
            # Create a simple mock adapter
            class MockPaymentAdapter:
                """Mock adapter for testing."""
                
                async def initiate_payment(self, request):
                    return type('Result', (), {
                        'success': True,
                        'transaction_id': 'mock_txn',
                        'gateway_payment_id': 'mock_gateway_id',
                        'payment_url': 'https://mock.example.com/pay',
                        'error_message': None,
                    })()
                
                async def verify_payment(self, request):
                    return type('Result', (), {
                        'verified': True,
                        'ref_id': 'mock_ref',
                        'error_code': None,
                        'gateway_response': {},
                    })()
                
                async def handle_callback(self, request):
                    return type('Result', (), {
                        'success': True,
                        'should_complete_transaction': True,
                        'error_message': None,
                    })()
                
                def get_gateway_name(self):
                    return "mock_gateway"
                
                def supports_pre_checkout(self):
                    return False
            
            mock_adapter = MockPaymentAdapter()
            
            # Try to create PaymentService with mock adapter
            # On unfixed code: This will fail because __init__ expects concrete types
            # On fixed code: This will succeed because __init__ accepts abstract interface
            try:
                # Check if PaymentService accepts payment_gateways parameter
                sig = inspect.signature(PaymentService.__init__)
                if 'payment_gateways' in sig.parameters:
                    # Fixed code path - should work
                    service = PaymentService(
                        session=None,  # type: ignore
                        payment_gateways={"mock_gateway": mock_adapter}
                    )
                    mock_injection_works = True
                else:
                    # Unfixed code path - concrete types expected
                    mock_injection_works = False
            except TypeError:
                mock_injection_works = False
            
            # This assertion will FAIL on unfixed code (proving bug exists)
            # This assertion will PASS on fixed code (proving bug is fixed)
            assert mock_injection_works, (
                "PaymentService should accept mock adapters implementing PaymentGatewayPort "
                "without requiring inheritance from concrete adapter classes"
            )
            
        except (ImportError, ModuleNotFoundError):
            # Protocol doesn't exist yet - this is the bug condition
            pytest.fail(
                "PaymentGatewayPort protocol doesn't exist. "
                "Cannot test mock injection without abstract interface."
            )
    
    def test_property_service_depends_on_concrete_types_not_abstraction(self):
        """
        Test: PaymentService depends on concrete types, not abstraction.
        
        This test verifies that the current implementation is tightly coupled
        to specific concrete adapters and cannot easily accept new payment gateways.
        
        On UNFIXED code: This test will FAIL (proving tight coupling exists)
        On FIXED code: This test will PASS (proving abstraction is used)
        """
        # Import lazily
        from sootak.modules.billing.application.payment_service import PaymentService
        
        # Get PaymentService constructor signature
        sig = inspect.signature(PaymentService.__init__)
        params = sig.parameters
        
        # Check if service uses abstract interface approach
        uses_abstract_interface = 'payment_gateways' in params
        
        # EXPECTED BEHAVIOR: Service supports abstract interface
        # This allows adding new payment gateways without modifying PaymentService
        
        # This assertion will FAIL on unfixed code (proving bug exists)
        # This assertion will PASS on fixed code (proving bug is fixed)
        assert uses_abstract_interface, (
            "PaymentService should support abstract interface (payment_gateways parameter) "
            "to allow adding new payment gateways without code modification."
        )


class TestBugConditionDocumentation:
    """
    Document the counterexamples found during bug condition exploration.
    
    These tests capture specific evidence of the bug for documentation purposes.
    """
    
    def test_document_payment_service_signature(self):
        """Document the current PaymentService.__init__ signature."""
        # Import lazily
        from sootak.modules.billing.application.payment_service import PaymentService
        
        sig = inspect.signature(PaymentService.__init__)
        
        # Capture the signature for documentation
        signature_str = str(sig)
        params = list(sig.parameters.keys())
        
        # On unfixed code, this will show concrete types
        # On fixed code, this will show abstract interface
        print(f"\nPaymentService.__init__ signature: {signature_str}")
        print(f"Parameters: {params}")
        
        # Document the bug condition
        if 'zarinpal_adapter' in params or 'bale_wallet_adapter' in params:
            print("\n[BUG DETECTED] PaymentService uses concrete adapter types:")
            if 'zarinpal_adapter' in params:
                print("  - zarinpal_adapter: ZarinpalAdapter | None")
            if 'bale_wallet_adapter' in params:
                print("  - bale_wallet_adapter: BaleWalletAdapter | None")
            print("\nThis violates the Dependency Inversion Principle.")
            print("Service should depend on abstract PaymentGatewayPort interface.")
    
    def test_document_adapter_methods(self):
        """Document the current adapter method signatures."""
        # Import lazily
        from sootak.modules.billing.infrastructure.payment_adapters import (
            BaleWalletAdapter,
            ZarinpalAdapter,
        )
        
        zarinpal_methods = [m for m in dir(ZarinpalAdapter) if not m.startswith('_')]
        bale_methods = [m for m in dir(BaleWalletAdapter) if not m.startswith('_')]
        
        print(f"\nZarinpalAdapter methods: {zarinpal_methods}")
        print(f"BaleWalletAdapter methods: {bale_methods}")
        
        # Check for common protocol methods
        common_methods = set(zarinpal_methods) & set(bale_methods)
        print(f"\nCommon methods: {common_methods}")
        
        # Document the bug condition
        protocol_methods = {'initiate_payment', 'verify_payment', 'get_gateway_name'}
        missing_protocol = not protocol_methods.issubset(common_methods)
        
        if missing_protocol:
            print("\n[BUG DETECTED] Adapters do NOT implement a common protocol:")
            print(f"  Expected protocol methods: {protocol_methods}")
            print(f"  Common methods found: {common_methods}")
            print("\nAdapters should implement PaymentGatewayPort protocol.")
