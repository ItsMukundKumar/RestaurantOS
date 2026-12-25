from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from restaurants.models import Membership


class RestaurantOrderConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        self.restaurant_id = self.scope["url_route"]["kwargs"]["restaurant_id"]
        if not await self._is_member():
            await self.close(code=4403)
            return
        self.group_name = f"restaurant_orders_{self.restaurant_id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def order_update(self, event):
        await self.send_json(
            {
                "event": event["event"],
                "order": event["order"],
            }
        )

    @database_sync_to_async
    def _is_member(self):
        user = self.scope["user"]
        return user.is_authenticated and Membership.objects.filter(
            restaurant_id=self.restaurant_id,
            user=user,
        ).exists()
