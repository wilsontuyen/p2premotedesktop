//! erd_rs — Rust native helpers for Easy Remote Desktop video path.
//!
//! Built as a `cdylib` and called from Python via `ctypes`.
//!
//! Tier 1 (video sender/receiver):
//!   * binary-delta encode/decode for dirty-region optimization
//!   (JPEG encode/decode remains on OpenCV in Python; can be ported later.)

use std::slice;

/// Status codes returned by C ABI functions.
const OK: i32 = 0;
const ERR_NULL_PTR: i32 = -1;
const ERR_BUFFER_TOO_SMALL: i32 = -2;
const ERR_INVALID_DELTA: i32 = -3;
const ERR_BASE64: i32 = -4;

// Standard Base64 alphabet (RFC 4648).
const B64_ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

// =========================================================================
// Binary-delta encode/decode (dirty-region optimization)
// =========================================================================

/// Encode a binary delta between two BGR frame buffers.
///
/// # C ABI
///
/// `curr` and `prev` point to BGR byte buffers of at least `len` bytes each
/// (row stride = `stride`, or `width*3` when `stride <= 0`).
///
/// Output buffer receives the delta packet:
///   [x:u32 BE][y:u32 BE][w:u32 BE][h:u32 BE][rle_mask bytes...][changed BGR pixels...]
///
/// Returns `OK` on success and writes total packet length to `*out_len`.
/// Returns `ERR_BUFFER_TOO_SMALL` when `out` cannot hold the packet.
#[no_mangle]
pub unsafe extern "C" fn erd_encode_delta(
    curr: *const u8,
    prev: *const u8,
    len: u32,
    width: i32,
    height: i32,
    stride: i32,
    out: *mut u8,
    out_capacity: u32,
    out_len: *mut u32,
) -> i32 {
    if curr.is_null() || prev.is_null() || out.is_null() || out_len.is_null() {
        return ERR_NULL_PTR;
    }
    if len == 0 || width <= 0 || height <= 0 {
        *out_len = 0;
        return OK;
    }

    let len = len as usize;
    let stride = if stride <= 0 { width as usize * 3 } else { stride as usize };

    let curr = slice::from_raw_parts(curr, len);
    let prev = slice::from_raw_parts(prev, len);
    let out = slice::from_raw_parts_mut(out, out_capacity as usize);

    // 1. Compute changed mask + bounding box over all pixels.
    let mut min_x = width as i32;
    let mut max_x: i32 = 0;
    let mut min_y = height as i32;
    let mut max_y: i32 = 0;
    let mut changed_count: usize = 0;

    for y in 0..height as usize {
        let row_start = y * stride;
        let row_end = row_start.saturating_add(width as usize * 3);
        if row_end > len {
            break;
        }
        for x in 0..width as usize {
            let idx = row_start + x * 3;
            if curr[idx] != prev[idx] || curr[idx + 1] != prev[idx + 1] || curr[idx + 2] != prev[idx + 2]
            {
                changed_count += 1;
                let x = x as i32;
                let y = y as i32;
                if x < min_x { min_x = x; }
                if x > max_x { max_x = x; }
                if y < min_y { min_y = y; }
                if y > max_y { max_y = y; }
            }
        }
    }

    if changed_count == 0 {
        *out_len = 0;
        return OK;
    }

    let bbox_w = (max_x - min_x + 1) as usize;
    let bbox_h = (max_y - min_y + 1) as usize;
    let region_len = bbox_w * bbox_h * 3;

    // 2. Extract current region inside bbox.
    let mut curr_region = Vec::with_capacity(region_len);
    for y in (min_y as usize)..=(max_y as usize) {
        let row_start = y * stride + (min_x as usize) * 3;
        for x in 0..bbox_w {
            let idx = row_start + x * 3;
            curr_region.extend_from_slice(&curr[idx..idx + 3]);
        }
    }

    // 3. Build mask (1 = changed) + collect changed pixel values.
    let mask_len = bbox_w * bbox_h;
    let mut mask = Vec::with_capacity(mask_len);
    let mut changed_pixels = Vec::with_capacity(changed_count * 3);

    for y in (min_y as usize)..=(max_y as usize) {
        let row_start = y * stride + (min_x as usize) * 3;
        for x in 0..bbox_w {
            let idx = row_start + x * 3;
            let region_idx = ((y - min_y as usize) * bbox_w + x) * 3;
            if curr[idx] != prev[idx] || curr[idx + 1] != prev[idx + 1] || curr[idx + 2] != prev[idx + 2]
            {
                mask.push(1u8);
                changed_pixels.extend_from_slice(&curr_region[region_idx..region_idx + 3]);
            } else {
                mask.push(0u8);
            }
        }
    }

    // 4. RLE-encode the mask (count, value) pairs, max count 255.
    let mut rle = Vec::with_capacity(mask.len().saturating_mul(2));
    let mut count: u8 = 1;
    for i in 1..mask.len() {
        if mask[i] == mask[i - 1] && count < 255 {
            count += 1;
        } else {
            rle.push(count);
            rle.push(mask[i - 1]);
            count = 1;
        }
    }
    rle.push(count);
    rle.push(mask[mask.len() - 1]);

    // 5. Assemble: 16-byte BE header + RLE + changed pixels.
    let mut header = [0u8; 16];
    header[0..4].copy_from_slice(&(min_x as u32).to_be_bytes());
    header[4..8].copy_from_slice(&(min_y as u32).to_be_bytes());
    header[8..12].copy_from_slice(&(bbox_w as u32).to_be_bytes());
    header[12..16].copy_from_slice(&(bbox_h as u32).to_be_bytes());

    let total = 16usize + rle.len() + changed_pixels.len();
    if total > out_capacity as usize {
        return ERR_BUFFER_TOO_SMALL;
    }

    let mut written = 0;
    out[written..written + 16].copy_from_slice(&header);
    written += 16;
    out[written..written + rle.len()].copy_from_slice(&rle);
    written += rle.len();
    out[written..written + changed_pixels.len()].copy_from_slice(&changed_pixels);
    *out_len = total as u32;

    OK
}

/// Decode a binary delta packet produced by `erd_encode_delta` into a full frame buffer.
///
/// `out` must already hold the previous frame's full data
/// (out_width * out_height * 3 bytes). Changed pixels from the delta are overlaid
/// at their absolute positions; unchanged pixels keep their previous values.
/// Returns number of bytes written into the region (== bbox_w * bbox_h * 3)
/// or a negative error code.
#[no_mangle]
pub unsafe extern "C" fn erd_decode_delta(
    delta: *const u8,
    delta_len: u32,
    out: *mut u8,
    out_width: i32,
    out_height: i32,
    out_capacity: u32,
) -> i32 {
    if delta.is_null() || out.is_null() {
        return ERR_NULL_PTR;
    }
    if delta_len < 16 {
        return ERR_INVALID_DELTA;
    }

    let delta = slice::from_raw_parts(delta, delta_len as usize);
    let out = slice::from_raw_parts_mut(out, out_capacity as usize);
    let out_width = out_width as usize;
    let out_height = out_height as usize;

    let bbox_x = u32::from_be_bytes([delta[0], delta[1], delta[2], delta[3]]) as usize;
    let bbox_y = u32::from_be_bytes([delta[4], delta[5], delta[6], delta[7]]) as usize;
    let bbox_w = u32::from_be_bytes([delta[8], delta[9], delta[10], delta[11]]) as usize;
    let bbox_h = u32::from_be_bytes([delta[12], delta[13], delta[14], delta[15]]) as usize;

    let full_frame_len = out_width.saturating_mul(out_height).saturating_mul(3);
    if full_frame_len > out.len() {
        return ERR_BUFFER_TOO_SMALL;
    }

    let region_pixel_count = bbox_w.saturating_mul(bbox_h);
    let region_byte_count = region_pixel_count.saturating_mul(3);

    // ---- Pass 1: parse RLE mask (count/value pairs) ---------------------
    let mut mask: Vec<u8> = Vec::with_capacity(region_pixel_count);
    let mut pos: usize = 16;
    let mut mask_idx: usize = 0;

    while mask_idx < region_pixel_count && pos + 1 <= delta.len() {
        let count = delta[pos] as usize;
        let val = delta[pos + 1];
        pos += 2;

        for _ in 0..count {
            if mask_idx >= region_pixel_count {
                break;
            }
            mask.push(val);
            mask_idx += 1;
        }
    }

    if mask.len() != region_pixel_count {
        return ERR_INVALID_DELTA;
    }

    // Pixel data starts right after all RLE pairs.
    let pixel_start = pos;

    // ---- Pass 2: write changed pixels at absolute frame positions -------
    let mut pixel_pos = pixel_start;
    let mut mask_idx = 0usize;
    for &val in &mask {
        if val == 1 {
            let region_y = mask_idx / bbox_w;
            let region_x = mask_idx % bbox_w;
            let full_y = bbox_y.saturating_add(region_y);
            let full_x = bbox_x.saturating_add(region_x);
            let full_idx = (full_y.saturating_mul(out_width).saturating_add(full_x)).saturating_mul(3);

            if pixel_pos + 2 < delta.len() && full_idx + 2 < out.len() {
                out[full_idx] = delta[pixel_pos];
                out[full_idx + 1] = delta[pixel_pos + 1];
                out[full_idx + 2] = delta[pixel_pos + 2];
                pixel_pos += 3;
            } else {
                return ERR_INVALID_DELTA;
            }
        }

        mask_idx += 1;
    }

    region_byte_count as i32
}

// =========================================================================
// Helpers
// =========================================================================

/// Return the ratio of changed pixels between two BGR buffers
/// (0.0 = identical, 1.0 = fully different).
#[no_mangle]
pub unsafe extern "C" fn erd_changed_ratio(curr: *const u8, prev: *const u8, len: u32) -> f32 {
    if curr.is_null() || prev.is_null() || len == 0 {
        return 1.0;
    }
    let len = len as usize;
    let curr = slice::from_raw_parts(curr, len);
    let prev = slice::from_raw_parts(prev, len);

    let mut changed: usize = 0;
    let mut total: usize = 0;
    let mut i = 0;
    while i + 2 < len {
        if curr[i] != prev[i] || curr[i + 1] != prev[i + 1] || curr[i + 2] != prev[i + 2] {
            changed += 1;
        }
        total += 1;
        i += 3;
    }
    if total == 0 {
        0.0
    } else {
        changed as f32 / total as f32
    }
}

/// Library version string (writes NUL-terminated into `out`, returns length).
#[no_mangle]
pub unsafe extern "C" fn erd_version(out: *mut u8, out_capacity: u32) -> i32 {
    if out.is_null() {
        return ERR_NULL_PTR;
    }
    let ver = b"erd_rs 0.1.0\0";
    let n = ver.len().min(out_capacity as usize);
    let out = slice::from_raw_parts_mut(out, n);
    out.copy_from_slice(&ver[..n]);
    (n - 1) as i32
}

// =========================================================================
// Base64 encode/decode (RFC 4648, with '=' padding)
// Replaces Python base64.b64encode / b64decode used for file transfer chunks.
// =========================================================================

/// Encode raw bytes to Base64 (ASCII).
///
/// # C ABI
/// `input` points to `len` bytes. `out` receives the NUL-terminated Base64 string.
/// Returns `OK` and writes string length (excluding NUL) to `*out_len`.
#[no_mangle]
pub unsafe extern "C" fn erd_base64_encode(
    input: *const u8,
    len: u32,
    out: *mut u8,
    out_capacity: u32,
    out_len: *mut u32,
) -> i32 {
    if input.is_null() || out.is_null() || out_len.is_null() {
        return ERR_NULL_PTR;
    }

    let len = len as usize;
    let input = slice::from_raw_parts(input, len);
    let out = slice::from_raw_parts_mut(out, out_capacity as usize);

    // Encoded length = 4 * ceil(len / 3)
    let enc_len = ((len + 2) / 3) * 4;
    if enc_len > out.len() {
        return ERR_BUFFER_TOO_SMALL;
    }

    let mut wi = 0usize;
    let mut i = 0usize;
    while i + 3 <= len {
        let b0 = input[i] as u32;
        let b1 = input[i + 1] as u32;
        let b2 = input[i + 2] as u32;
        let triple = (b0 << 16) | (b1 << 8) | b2;
        out[wi] = B64_ALPHABET[((triple >> 18) & 0x3F) as usize];
        out[wi + 1] = B64_ALPHABET[((triple >> 12) & 0x3F) as usize];
        out[wi + 2] = B64_ALPHABET[((triple >> 6) & 0x3F) as usize];
        out[wi + 3] = B64_ALPHABET[(triple & 0x3F) as usize];
        wi += 4;
        i += 3;
    }

    let remaining = len - i;
    if remaining == 1 {
        let b0 = input[i] as u32;
        out[wi] = B64_ALPHABET[((b0 >> 2) & 0x3F) as usize];
        out[wi + 1] = B64_ALPHABET[((b0 << 4) & 0x3F) as usize];
        out[wi + 2] = b'=';
        out[wi + 3] = b'=';
        wi += 4;
    } else if remaining == 2 {
        let b0 = input[i] as u32;
        let b1 = input[i + 1] as u32;
        out[wi] = B64_ALPHABET[((b0 >> 2) & 0x3F) as usize];
        out[wi + 1] = B64_ALPHABET[(((b0 << 4) | (b1 >> 4)) & 0x3F) as usize];
        out[wi + 2] = B64_ALPHABET[((b1 << 2) & 0x3F) as usize];
        out[wi + 3] = b'=';
        wi += 4;
    }

    *out_len = wi as u32;
    OK
}

/// Decode a Base64 string back to raw bytes.
///
/// # C ABI
/// `input` points to `len` ASCII bytes (may include '=' padding and whitespace).
/// `out` receives the decoded binary data.
/// Returns `OK` and writes byte length to `*out_len`.
#[no_mangle]
pub unsafe extern "C" fn erd_base64_decode(
    input: *const u8,
    len: u32,
    out: *mut u8,
    out_capacity: u32,
    out_len: *mut u32,
) -> i32 {
    if input.is_null() || out.is_null() || out_len.is_null() {
        return ERR_NULL_PTR;
    }

    let input = slice::from_raw_parts(input, len as usize);
    let out = slice::from_raw_parts_mut(out, out_capacity as usize);

    // Build decode table (-1 = invalid/whitespace/padding).
    let mut table = [-1i32; 256];
    for (i, &c) in B64_ALPHABET.iter().enumerate() {
        table[c as usize] = i as i32;
    }

    // First pass: count valid sextet characters (skip whitespace and '=').
    let mut valid_count = 0usize;
    for &c in input {
        if table[c as usize] >= 0 {
            valid_count += 1;
        }
    }

    if valid_count == 0 {
        *out_len = 0;
        return OK;
    }

    // Number of full 4-sextet groups and leftover.
    let full_groups = valid_count / 4;
    let remainder = valid_count % 4;
    let max_dec = full_groups * 3 + if remainder > 0 { remainder - 1 } else { 0 };
    if max_dec > out.len() {
        return ERR_BUFFER_TOO_SMALL;
    }

    // Second pass: decode group by group.
    let mut wi = 0usize;
    let mut buf = [0u32; 4];
    let mut bi = 0usize;

    for &c in input {
        let t = table[c as usize];
        if t < 0 {
            continue; // skip whitespace and '=' padding
        }
        buf[bi] = t as u32;
        bi += 1;
        if bi == 4 {
            let quad = (buf[0] << 18) | (buf[1] << 12) | (buf[2] << 6) | buf[3];
            out[wi] = (quad >> 16) as u8;
            out[wi + 1] = (quad >> 8) as u8;
            out[wi + 2] = quad as u8;
            wi += 3;
            bi = 0;
        }
    }

    // Handle leftover (no-padding base64): 2 chars -> 1 byte, 3 chars -> 2 bytes.
    if bi == 2 {
        let quad = (buf[0] << 18) | (buf[1] << 12);
        out[wi] = (quad >> 16) as u8;
        wi += 1;
    } else if bi == 3 {
        let quad = (buf[0] << 18) | (buf[1] << 12) | (buf[2] << 6);
        out[wi] = (quad >> 16) as u8;
        out[wi + 1] = (quad >> 8) as u8;
        wi += 2;
    }

    *out_len = wi as u32;
    OK
}
