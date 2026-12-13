-- Format displayed altitudes without changing mission physics or distances.
EscalationAltitude = {}

function EscalationAltitude.unit(side)
  local settings = type(dcsRetribution) == 'table' and dcsRetribution or {}
  local mode = settings.messageAltitudeUnits or 'native'
  if mode == 'feet' then return 'ft' end
  if mode == 'meters' then return 'm' end
  if type(side) == 'string' then side = string.lower(side) end
  return (side == 2 or side == 'blue') and 'ft' or 'm'
end

function EscalationAltitude.value(meters, side)
  return EscalationAltitude.unit(side) == 'ft' and meters / 0.3048 or meters
end

function EscalationAltitude.format(meters, side)
  return string.format('%.0f %s', EscalationAltitude.value(meters, side),
    EscalationAltitude.unit(side))
end
