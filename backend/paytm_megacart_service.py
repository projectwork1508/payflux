"""
Paytm Integration Service (Alias for PaytmService)
Backward compatibility layer for PaytmMegacartService
"""

from paytm_service import PaytmService, paytm_service, PaytmMegacartService, paytm_megacart_service

__all__ = ['PaytmService', 'paytm_service', 'PaytmMegacartService', 'paytm_megacart_service']
