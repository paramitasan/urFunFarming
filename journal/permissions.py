from accounts.permissions import IsOwnerOrReadOnly


class IsPlantingOwnerOrReadOnly(IsOwnerOrReadOnly):
    # A planting has no owner field of its own: its owner is the owner of its garden
    message = 'You can only change your own plants.'

    def get_owner_id(self, planting):
        return planting.garden.owner_id

class IsEntryOwnerOrReadOnly(IsOwnerOrReadOnly):
    # An entry belongs to whoever owns the garden its planting is in
    message = 'You can only change your own entries.'

    def get_owner_id(self, entry):
        return entry.planting.garden.owner_id