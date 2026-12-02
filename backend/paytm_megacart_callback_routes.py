"""
Paytm Megacart Callback Routes (Backward Compatibility Wrapper)
Forwards to unified Paytm callback handler
"""

from paytm_callback_routes import paytm_callback_bp as paytm_megacart_callback_bp

__all__ = ['paytm_megacart_callback_bp']
