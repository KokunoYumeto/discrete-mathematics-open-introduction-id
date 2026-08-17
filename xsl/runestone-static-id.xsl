<?xml version="1.0" encoding="UTF-8"?>

<!-- Indonesian labels for Runestone exercises converted to static PreTeXt.

     PreTeXt 2.27.0 hard-codes these labels in
     pretext-runestone-static.xsl.  Most templates can be reused through
     xsl:apply-imports and a small result-tree localization pass.  The Parson
     template creates an attribute on its caller, so it is reproduced below
     with only Either/Or localized; wrapping that template in a result tree
     would lose the caller attribute. -->

<xsl:stylesheet xmlns:xsl="http://www.w3.org/1999/XSL/Transform"
                xmlns:exsl="http://exslt.org/common"
                extension-element-prefixes="exsl"
                version="1.0">

<xsl:template match="*[@exercise-interactive = 'truefalse'
                       or @exercise-interactive = 'multiplechoice']"
              mode="runestone-to-static">
    <xsl:variable name="static-english">
        <xsl:apply-imports/>
    </xsl:variable>
    <xsl:apply-templates select="exsl:node-set($static-english)/node()"
                         mode="localize-runestone-static-id"/>
</xsl:template>

<xsl:template match="@*|node()" mode="localize-runestone-static-id">
    <xsl:copy>
        <xsl:apply-templates select="@*|node()" mode="localize-runestone-static-id"/>
    </xsl:copy>
</xsl:template>

<xsl:template match="text()[. = 'True or False?']" mode="localize-runestone-static-id">
    <xsl:text>Benar atau Salah?</xsl:text>
</xsl:template>

<xsl:template match="text()[. = 'True.']" mode="localize-runestone-static-id">
    <xsl:text>Benar.</xsl:text>
</xsl:template>

<xsl:template match="text()[. = 'False.']" mode="localize-runestone-static-id">
    <xsl:text>Salah.</xsl:text>
</xsl:template>

<xsl:template match="text()[. = 'Correct']" mode="localize-runestone-static-id">
    <xsl:text>Benar</xsl:text>
</xsl:template>

<xsl:template match="text()[. = 'Incorrect']" mode="localize-runestone-static-id">
    <xsl:text>Salah</xsl:text>
</xsl:template>

<!-- Parson (vertical), copied from pinned PreTeXt 2.27.0 with only the two
     reader-facing alternative labels localized. -->
<xsl:template match="*[@exercise-interactive = 'parson']" mode="runestone-to-static">
    <xsl:variable name="language">
        <xsl:apply-templates select="." mode="get-programming-language"/>
    </xsl:variable>
    <xsl:variable name="b-natural" select="($language = '') or ($language = 'natural')"/>
    <xsl:attribute name="language">
        <xsl:value-of select="$language"/>
    </xsl:attribute>
    <xsl:variable name="b-indent" select="@indentation = 'hide'"/>
    <xsl:variable name="b-numbered" select="(blocks/@numbered = 'left') or (blocks/@numbered = 'right')"/>
    <xsl:copy-of select="statement/preceding-sibling::*"/>
    <statement>
        <xsl:copy-of select="statement/node()"/>
        <xsl:variable name="list-type">
            <xsl:choose>
                <xsl:when test="$b-numbered">
                    <xsl:text>ol</xsl:text>
                </xsl:when>
                <xsl:otherwise>
                    <xsl:text>ul</xsl:text>
                </xsl:otherwise>
            </xsl:choose>
        </xsl:variable>
        <p>
            <xsl:element name="{$list-type}">
                <xsl:if test="$list-type = 'ol'">
                    <xsl:attribute name="marker">
                        <xsl:text>1.</xsl:text>
                    </xsl:attribute>
                </xsl:if>
                <xsl:for-each select="blocks/block">
                    <xsl:sort select="@order"/>
                    <li>
                        <xsl:choose>
                            <xsl:when test="choice">
                                <xsl:element name="{$list-type}">
                                    <xsl:attribute name="marker">
                                        <xsl:choose>
                                            <xsl:when test="$list-type = 'ol'">
                                                <xsl:text>(a)</xsl:text>
                                            </xsl:when>
                                            <xsl:when test="$list-type = 'ul'">
                                                <xsl:text/>
                                            </xsl:when>
                                        </xsl:choose>
                                    </xsl:attribute>
                                    <xsl:for-each select="choice">
                                        <li>
                                            <xsl:if test="$list-type = 'ul'">
                                                <xsl:choose>
                                                    <xsl:when test="not(preceding-sibling::choice)">
                                                        <p>Salah satu:</p>
                                                    </xsl:when>
                                                    <xsl:otherwise>
                                                        <p>Atau:</p>
                                                    </xsl:otherwise>
                                                </xsl:choose>
                                            </xsl:if>
                                            <xsl:choose>
                                                <xsl:when test="$b-natural">
                                                    <xsl:copy-of select="node()"/>
                                                </xsl:when>
                                                <xsl:otherwise>
                                                    <p>
                                                        <cd>
                                                            <xsl:choose>
                                                                <xsl:when test="$b-indent">
                                                                    <xsl:apply-templates select="." mode="strip-cline-indentation"/>
                                                                </xsl:when>
                                                                <xsl:otherwise>
                                                                    <xsl:copy-of select="node()"/>
                                                                </xsl:otherwise>
                                                            </xsl:choose>
                                                        </cd>
                                                    </p>
                                                </xsl:otherwise>
                                            </xsl:choose>
                                        </li>
                                    </xsl:for-each>
                                </xsl:element>
                            </xsl:when>
                            <xsl:otherwise>
                                <xsl:choose>
                                    <xsl:when test="$b-natural">
                                        <xsl:copy-of select="node()"/>
                                    </xsl:when>
                                    <xsl:otherwise>
                                        <cd>
                                            <xsl:choose>
                                                <xsl:when test="$b-indent">
                                                    <xsl:apply-templates select="." mode="strip-cline-indentation"/>
                                                </xsl:when>
                                                <xsl:otherwise>
                                                    <xsl:attribute name="showspaces">
                                                        <xsl:text>all</xsl:text>
                                                    </xsl:attribute>
                                                    <xsl:text>&#xa;</xsl:text>
                                                    <xsl:copy-of select="node()"/>
                                                </xsl:otherwise>
                                            </xsl:choose>
                                        </cd>
                                    </xsl:otherwise>
                                </xsl:choose>
                            </xsl:otherwise>
                        </xsl:choose>
                    </li>
                </xsl:for-each>
            </xsl:element>
        </p>
    </statement>
    <xsl:copy-of select="answer"/>
    <xsl:if test="$b-numbered">
        <answer>
            <p>
                <xsl:for-each select="blocks/block">
                    <xsl:if test="not(@correct = 'no')">
                        <xsl:value-of select="@order"/>
                        <xsl:if test="choice">
                            <xsl:for-each select="choice">
                                <xsl:if test="@correct = 'yes'">
                                    <xsl:number format="a"/>
                                </xsl:if>
                            </xsl:for-each>
                        </xsl:if>
                        <xsl:if test="following-sibling::block">
                            <xsl:text>, </xsl:text>
                        </xsl:if>
                    </xsl:if>
                </xsl:for-each>
            </p>
        </answer>
    </xsl:if>
    <xsl:copy-of select="solution"/>
    <solution>
        <xsl:choose>
            <xsl:when test="$b-natural">
                <xsl:variable name="list-type">
                    <xsl:choose>
                        <xsl:when test="$b-numbered">
                            <xsl:text>dl</xsl:text>
                        </xsl:when>
                        <xsl:otherwise>
                            <xsl:text>ul</xsl:text>
                        </xsl:otherwise>
                    </xsl:choose>
                </xsl:variable>
                <p>
                    <xsl:element name="{$list-type}">
                        <xsl:if test="$list-type = 'dl'">
                            <xsl:attribute name="width">
                                <xsl:text>narrow</xsl:text>
                            </xsl:attribute>
                        </xsl:if>
                        <xsl:for-each select="blocks/block">
                            <xsl:if test="not(@correct = 'no')">
                                <li>
                                    <xsl:if test="$list-type = 'dl'">
                                        <title>
                                            <xsl:value-of select="@order"/>
                                            <xsl:if test="choice">
                                                <xsl:for-each select="choice">
                                                    <xsl:if test="@correct = 'yes'">
                                                        <xsl:number format="a"/>
                                                    </xsl:if>
                                                </xsl:for-each>
                                            </xsl:if>
                                        </title>
                                    </xsl:if>
                                    <xsl:choose>
                                        <xsl:when test="choice">
                                            <xsl:for-each select="choice">
                                                <xsl:if test="@correct = 'yes'">
                                                    <xsl:copy-of select="node()"/>
                                                </xsl:if>
                                            </xsl:for-each>
                                        </xsl:when>
                                        <xsl:otherwise>
                                            <xsl:copy-of select="node()"/>
                                        </xsl:otherwise>
                                    </xsl:choose>
                                </li>
                            </xsl:if>
                        </xsl:for-each>
                    </xsl:element>
                </p>
            </xsl:when>
            <xsl:otherwise>
                <program>
                    <xsl:attribute name="language">
                        <xsl:value-of select="$language"/>
                    </xsl:attribute>
                    <input>
                        <xsl:for-each select="blocks/block">
                            <xsl:if test="not(@correct = 'no')">
                                <xsl:choose>
                                    <xsl:when test="choice">
                                        <xsl:for-each select="choice">
                                            <xsl:if test="@correct = 'yes'">
                                                <xsl:for-each select="cline">
                                                    <xsl:value-of select="."/>
                                                    <xsl:text>&#xa;</xsl:text>
                                                </xsl:for-each>
                                            </xsl:if>
                                        </xsl:for-each>
                                    </xsl:when>
                                    <xsl:otherwise>
                                        <xsl:for-each select="cline">
                                            <xsl:value-of select="."/>
                                            <xsl:text>&#xa;</xsl:text>
                                        </xsl:for-each>
                                    </xsl:otherwise>
                                </xsl:choose>
                            </xsl:if>
                        </xsl:for-each>
                    </input>
                </program>
            </xsl:otherwise>
        </xsl:choose>
    </solution>
</xsl:template>

<!-- Clickable Area, copied from pinned PreTeXt 2.27.0 because adjacent
     literal text nodes coalesce and cannot be localized safely in the
     result-tree pass above. -->
<xsl:template match="*[@exercise-interactive = 'clickablearea']" mode="runestone-to-static">
    <xsl:copy-of select="statement/preceding-sibling::*"/>
    <statement>
        <xsl:copy-of select="statement/node()"/>
        <xsl:apply-templates select="areas" mode="static-areas"/>
    </statement>
    <xsl:copy-of select="hint"/>
    <xsl:copy-of select="answer"/>
    <answer>
        <p>
            <xsl:text>Benar: </xsl:text>
            <xsl:for-each select="areas//area[not(@correct = 'no')]">
                <xsl:apply-templates select="." mode="answer-areas"/>
                <xsl:if test="not(position() = last())">
                    <xsl:text>; </xsl:text>
                </xsl:if>
            </xsl:for-each>
            <xsl:text>.</xsl:text>
            <xsl:text> </xsl:text>
            <xsl:text>Salah: </xsl:text>
            <xsl:for-each select="areas//area[@correct = 'no']">
                <xsl:apply-templates select="." mode="answer-areas"/>
                <xsl:if test="not(position() = last())">
                    <xsl:text>; </xsl:text>
                </xsl:if>
            </xsl:for-each>
            <xsl:text>.</xsl:text>
        </p>
        <xsl:copy-of select="feedback/node()"/>
    </answer>
    <xsl:copy-of select="solution"/>
    <xsl:if test="not(areas/cline)">
        <solution>
            <xsl:apply-templates select="areas/node()" mode="solution-areas"/>
        </solution>
    </xsl:if>
</xsl:template>

</xsl:stylesheet>
