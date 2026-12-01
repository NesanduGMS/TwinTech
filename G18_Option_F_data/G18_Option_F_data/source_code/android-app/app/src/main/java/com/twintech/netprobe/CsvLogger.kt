package com.twintech.netprobe

import java.io.BufferedWriter
import java.io.File
import java.io.FileOutputStream
import java.io.OutputStreamWriter

/** Appends one line per row and flushes immediately so a crash loses at most one row. */
class CsvLogger(val file: File) {
    private val writer: BufferedWriter
    var rows = 0
        private set
    private var closed = false

    init {
        file.parentFile?.mkdirs()
        val isNew = !file.exists() || file.length() == 0L
        writer = BufferedWriter(OutputStreamWriter(FileOutputStream(file, true), Charsets.UTF_8))
        if (isNew) {
            writer.write(SampleRow.HEADER)
            writer.newLine()
            writer.flush()
        }
    }

    @Synchronized
    fun write(row: SampleRow) {
        if (closed) return   // a probe finishing after Stop must not crash the app
        try {
            writer.write(row.toCsv())
            writer.newLine()
            writer.flush()
            rows++
        } catch (_: java.io.IOException) {
        }
    }

    @Synchronized
    fun close() {
        closed = true
        runCatching { writer.close() }
    }
}
