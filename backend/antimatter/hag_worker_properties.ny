module antimatter.hag_worker_properties

import nil.std.core
import nil.std.collections
import nil.std.io
import nil.std.net.dbus
import nil.std.security
import nil.std.text

const interface_prefix = "org.freedesktop.systemd1."
const manager_path = "/org/freedesktop/systemd1"
const malformed = "The verified HAG user manager returned invalid unit facts."

pub struct HagUnitProperty
    value: text
    number: i64
end struct

fn pad(bytes: text, boundary: i64) -> text
    let size = nil.std.text::length(bytes)
    return bytes + repeat(from_byte(0), (boundary - size % boundary) % boundary)
end fn

fn uint32(value: i64) -> text
    return from_byte(value & 255) + from_byte((value >> 8) & 255) +
           from_byte((value >> 16) & 255) + from_byte((value >> 24) & 255)
end fn

fn wire_string(value: text) -> text
    return uint32(nil.std.text::length(value)) + value + from_byte(0)
end fn

fn array_data(prefix: text, alignment: i64, data: text) -> text
    return pad(pad(prefix, 4) + uint32(nil.std.text::length(data)), alignment) + data
end fn

fn string_array(prefix: text, values: array<text>) -> text
    let mut payload = ""
    for item in values
        payload = pad(payload, 4) + wire_string(item)
    end for
    return array_data(prefix, 4, payload)
end fn

pub fn encode_hag_get_property(path: text, owner: text, name: text, serial: i64) -> Result<text, text>
    let body = pad(wire_string(interface_prefix + owner), 4) + wire_string(name)
    return dbus_method_frame(path, "org.freedesktop.DBus.Properties", "Get", serial, "ss", body, 0)
end fn

pub fn encode_hag_stop_call(unit: text, serial: i64) -> Result<text, text>
    let body = pad(wire_string(unit), 4) + wire_string("fail")
    return dbus_method_frame(manager_path, interface_prefix + "Manager", "StopUnit", serial, "ss", body, 0)
end fn

pub fn encode_hag_job_call(method: text, job: i64, serial: i64) -> Result<text, text>
    if job < 1 or job > 4294967295 or (method != "GetJob" and method != "CancelJob") then
        return Result.Error(malformed)
    end if
    return dbus_method_frame(manager_path, interface_prefix + "Manager", method, serial, "u", uint32(job), 0)
end fn

fn alignment(at: i64, boundary: i64) -> i64
    return at + (boundary - at % boundary) % boundary
end fn

fn zeroes(bytes: text, start: i64, stop: i64) -> bool
    return start <= stop and stop <= nil.std.text::length(bytes) and substring(bytes, start, stop - start) == repeat(from_byte(0), stop - start)
end fn

fn word(bytes: text, at: i64, little: bool) -> i64
    let data = to_bytes(bytes)
    let cap = nil.std.text::length(bytes)
    return if little then read_u32_le(data, at, cap).unwrap_or(-1) else read_u32_be(data, at, cap).unwrap_or(-1) end if
end fn

fn end_string(bytes: text, at: i64, little: bool) -> Result<text, text>
    let count = word(bytes, at, little)
    if count < 0 or count > 4096 or at + count + 5 != nil.std.text::length(bytes) or byte_at(bytes, at + count + 4) != 0 then
        return Result.Error(malformed)
    end if
    let value = substring(bytes, at + 4, count)
    if not is_valid_utf8(to_bytes(value), false) then return Result.Error(malformed) end if
    return Result.Ok(value)
end fn

fn worker_command_matches(bytes: text, start: i64, little: bool, command: array<text>, flags: array<text>) -> bool
    if not little or command.len() == 0 then return false end if
    let element = alignment(start + 4, 8)
    let size = word(bytes, start, little)
    let expected = string_array(string_array(wire_string(command[0]), command), flags)
    let status = alignment(nil.std.text::length(expected), 8)
    # One command struct. Four timestamps and three status integers follow
    # its exact executable, argv and flags.
    return size == status + 44 and element + size == nil.std.text::length(bytes) and zeroes(bytes, start + 4, element) and
           substring(bytes, element, nil.std.text::length(expected)) == expected and
           zeroes(bytes, element + nil.std.text::length(expected), element + status)
end fn

pub fn decode_hag_unit_property(reply: DbusMethodReply, signature: text, command: array<text>) -> Result<HagUnitProperty, text>
    let bytes = reply.body
    let size = nil.std.text::length(bytes)
    let prefix = nil.std.text::length(signature) + 2
    let at = alignment(prefix, if signature == "(uo)" then 8 else 4 end if)
    if reply.error_name != "" or reply.signature != "v" or size > 16384 or
       byte_at(bytes, 0) != prefix - 2 or substring(bytes, 1, prefix - 2) != signature or not zeroes(bytes, prefix - 1, at) then
        return Result.Error(malformed)
    end if
    let little = reply.little_endian
    if signature == "a(sasasttttuii)" then
        if not worker_command_matches(bytes, at, little, command, ["no-env-expand"]) then return Result.Error(malformed) end if
        return Result.Ok(HagUnitProperty { value: "", number: 0 })
    end if
    let numeric = word(bytes, at, little)
    if signature == "b" or signature == "u" then
        if size != at + 4 or numeric < 0 or (signature == "b" and numeric > 1) then return Result.Error(malformed) end if
        return Result.Ok(HagUnitProperty { value: "", number: numeric })
    end if
    if signature == "ay" then
        if numeric != 16 or size != at + 20 then return Result.Error(malformed) end if
        let value = hex_encode(vec_from(to_bytes(substring(bytes, at + 4, 16))))
        return Result.Ok(HagUnitProperty { value: value, number: 0 })
    end if
    if signature != "s" and signature != "(uo)" then return Result.Error(malformed) end if
    let read_at = if signature == "s" then at else at + 4 end if
    let value = end_string(bytes, read_at, little)
    if value.is_error() then return Result.Error(malformed) end if
    return Result.Ok(HagUnitProperty { value: value.unwrap(), number: if signature == "s" then 0 else numeric end if })
end fn

pub fn registered_command_matches(reply: DbusMethodReply, command: array<text>) -> bool
    let shape = "a(sasasttttuii)"
    let offset = alignment(nil.std.text::length(shape) + 2, 4)
    let header = from_byte(nil.std.text::length(shape)) + shape + from_byte(0)
    return reply.error_name == "" and reply.signature == "v" and nil.std.text::length(reply.body) <= 16384 and
           starts_with(reply.body, pad(header, 4)) and
           (worker_command_matches(reply.body, offset, reply.little_endian, command, []) or
            worker_command_matches(reply.body, offset, reply.little_endian, command, ["no-env-expand"]))
end fn

pub fn registered_strings_match(reply: DbusMethodReply, expected: array<text>) -> bool
    return reply.error_name == "" and reply.signature == "v" and reply.little_endian and
           reply.body == string_array(from_byte(2) + "as" + from_byte(0), expected)
end fn

pub fn encode_registered_start(unit: text, serial: i64) -> Result<text, text>
    let body = pad(wire_string(unit), 4) + wire_string("fail")
    return dbus_method_frame(manager_path, interface_prefix + "Manager", "StartUnit", serial, "ss", body, 0)
end fn

fn property_header(body: text, name: text, signature: text) -> text
    return pad(body, 8) + wire_string(name) + from_byte(nil.std.text::length(signature)) + signature + from_byte(0)
end fn

fn string_property(body: text, name: text, value: text) -> text
    return pad(property_header(body, name, "s"), 4) + wire_string(value)
end fn

fn integer_property(body: text, name: text, value: i64) -> text
    return pad(property_header(body, name, "t"), 8) + uint32(value) + uint32(value >> 32)
end fn

# The caller supplies the exact command from the verified native worker plan.
# StandardOutput and StandardError share FD index 0, the app-owned pipe.
pub fn encode_hag_start_call(unit: text, command: array<text>, runtime_seconds: i64,
                              memory_max: i64, memory_high: i64, tasks_max: i64, cpu_percent: i64) -> Result<text, text>
    if command.len() == 0 or command.len() > 32 or runtime_seconds < 30 or runtime_seconds > 1800 then
        return Result.Error("Invalid HAG transient worker properties.")
    end if
    for item in command
        if nil.std.text::length(item) > 4096 or not is_valid_utf8(to_bytes(item), false) then
            return Result.Error("Invalid HAG transient worker arguments.")
        end if
    end for
    let mut properties = string_property("", "Description", "Antimatter HAG " + unit)
    properties = string_property(properties, "Type", "exec")
    properties = string_property(properties, "Slice", "app.slice")
    properties = string_property(properties, "CollectMode", "inactive-or-failed")
    properties = string_property(properties, "OOMPolicy", "stop")
    properties = string_property(properties, "Restart", "no")
    properties = string_property(properties, "KillMode", "control-group")
    properties = string_property(properties, "StandardInput", "null")
    properties = integer_property(properties, "MemoryMax", memory_max)
    properties = integer_property(properties, "MemoryHigh", memory_high)
    properties = integer_property(properties, "MemorySwapMax", 0)
    properties = integer_property(properties, "TasksMax", tasks_max)
    properties = integer_property(properties, "CPUQuotaPerSecUSec", cpu_percent * 10000)
    properties = integer_property(properties, "RuntimeMaxUSec", runtime_seconds * 1000000)
    properties = integer_property(properties, "TimeoutStopUSec", 65000000)
    properties = array_data(property_header(properties, "CPUAffinity", "ay"), 1, from_byte(3))
    properties = pad(property_header(properties, "NoNewPrivileges", "b"), 4) + uint32(1)
    properties = string_array(property_header(properties, "UnsetEnvironment", "as"), ["BEHOLDD_HAG_PRIVATE_CGROUP"])
    properties = pad(property_header(properties, "StandardOutputFileDescriptor", "h"), 4) + uint32(0)
    properties = pad(property_header(properties, "StandardErrorFileDescriptor", "h"), 4) + uint32(0)
    let exec = string_array(string_array(wire_string(command[0]), command), ["no-env-expand"])
    properties = array_data(property_header(properties, "ExecStartEx", "a(sasas)"), 8, exec)
    let header = pad(wire_string(unit), 4) + wire_string("fail")
    let body = array_data(array_data(header, 8, properties), 8, "")
    return dbus_method_frame("/org/freedesktop/systemd1", "org.freedesktop.systemd1.Manager", "StartTransientUnit", 1,
                             "ssa(sv)a(sa(sv))", body, 1)
end fn
