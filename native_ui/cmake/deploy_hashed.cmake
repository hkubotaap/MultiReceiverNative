# Install a built library next to its Python loader under a content-hash name, with a manifest naming it:
# <TARGET_DIR>/<NAME>_<sha256[:16]><suffix> and <TARGET_DIR>/<NAME>.json {"abi", "library", "sha256"}.
# A file already loaded by a running process is never overwritten (a new build gets a new name), and the
# manifest is replaced in one step. Run with -DSOURCE= -DTARGET_DIR= -DNAME= -DABI=.
foreach(required SOURCE TARGET_DIR NAME ABI)
    if(NOT DEFINED ${required})
        message(FATAL_ERROR "deploy_hashed.cmake needs -D${required}=")
    endif()
endforeach()
file(SHA256 "${SOURCE}" hash)
string(SUBSTRING "${hash}" 0 16 short)
get_filename_component(suffix "${SOURCE}" LAST_EXT)
set(library "${NAME}_${short}${suffix}")
file(MAKE_DIRECTORY "${TARGET_DIR}")
if(NOT EXISTS "${TARGET_DIR}/${library}")
    file(COPY_FILE "${SOURCE}" "${TARGET_DIR}/${library}.part")
    file(RENAME "${TARGET_DIR}/${library}.part" "${TARGET_DIR}/${library}")
endif()
file(SHA256 "${TARGET_DIR}/${library}" installed)
if(NOT installed STREQUAL hash)
    message(FATAL_ERROR "Installed ${library} does not match the build")
endif()
file(WRITE "${TARGET_DIR}/${NAME}.json.part" "{\n  \"abi\": ${ABI},\n  \"library\": \"${library}\",\n  \"sha256\": \"${hash}\"\n}\n")
file(RENAME "${TARGET_DIR}/${NAME}.json.part" "${TARGET_DIR}/${NAME}.json")
